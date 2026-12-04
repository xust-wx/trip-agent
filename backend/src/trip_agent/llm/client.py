from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Protocol, TypeVar, runtime_checkable

from openai import AsyncOpenAI, BadRequestError
from pydantic import BaseModel, ValidationError

from trip_agent.core.config import Settings, _has_real_key, get_settings

T = TypeVar("T", bound=BaseModel)

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


@dataclass
class LLMUsage:
    """单次 LLM 调用的 Token 消耗与耗时统计（供 TraceCollector 聚合）。"""

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    elapsed_ms: float
    model: str


UsageCallback = Callable[[LLMUsage], None]


@runtime_checkable
class LLMClientProtocol(Protocol):
    """LLM 客户端统一抽象协议（同时兼容真实 LLMClient 与离线 MockLLMClient）。"""

    @property
    def is_configured(self) -> bool: ...

    async def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> str: ...

    def stream_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> AsyncIterator[str]: ...

    async def complete_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        temperature: float | None = None,
        max_retries: int = 2,
    ) -> T: ...


def _extract_json_text(raw: str) -> str:
    text = raw.strip()
    match = _JSON_BLOCK_RE.search(text)
    if match:
        return match.group(1).strip()
    return text


class LLMClient:
    """OpenAI 兼容异步客户端，默认面向 DeepSeek，支持流式生成与强类型 Structured Output。"""

    def __init__(
        self,
        settings: Settings | None = None,
        on_usage: UsageCallback | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.on_usage = on_usage
        self._client: AsyncOpenAI | None = None

    @property
    def is_configured(self) -> bool:
        return self.settings.llm_mode != "mock" and _has_real_key(self.settings.llm_api_key)

    def _get_client(self) -> AsyncOpenAI:
        if not self.is_configured:
            raise RuntimeError(
                "LLM_API_KEY 未配置，请在 backend/.env 中填入你的 DeepSeek API Key。"
            )
        if self._client is None:
            self._client = AsyncOpenAI(
                api_key=self.settings.llm_api_key,
                base_url=self.settings.llm_base_url,
                timeout=self.settings.llm_timeout_seconds,
            )
        return self._client

    def _emit_usage(
        self,
        prompt_tokens: int,
        completion_tokens: int,
        elapsed_ms: float,
    ) -> None:
        if self.on_usage is None:
            return
        self.on_usage(
            LLMUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
                elapsed_ms=round(elapsed_ms, 2),
                model=self.settings.llm_model,
            )
        )

    async def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> str:
        client = self._get_client()
        t0 = time.perf_counter()
        resp = await client.chat.completions.create(
            model=self.settings.llm_model,
            temperature=self.settings.llm_temperature if temperature is None else temperature,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        content = (resp.choices[0].message.content or "").strip()
        usage = resp.usage
        p_tok = int(usage.prompt_tokens) if usage else max(1, len(system_prompt + user_prompt) // 2)
        c_tok = int(usage.completion_tokens) if usage else max(1, len(content) // 2)
        self._emit_usage(p_tok, c_tok, elapsed_ms)
        return content

    async def stream_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        """流式生成文本片段，优先通过 include_usage 获取真实 Token 统计，不支持时降级估算。"""
        client = self._get_client()
        temp = self.settings.llm_temperature if temperature is None else temperature
        msgs = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        t0 = time.perf_counter()
        try:
            stream = await client.chat.completions.create(
                model=self.settings.llm_model,
                temperature=temp,
                stream=True,
                stream_options={"include_usage": True},
                messages=msgs,  # type: ignore[arg-type]
            )
        except BadRequestError:
            stream = await client.chat.completions.create(
                model=self.settings.llm_model,
                temperature=temp,
                stream=True,
                messages=msgs,  # type: ignore[arg-type]
            )

        collected_len = 0
        real_usage: tuple[int, int] | None = None
        async for chunk in stream:
            if getattr(chunk, "usage", None):
                u = chunk.usage
                real_usage = (int(u.prompt_tokens), int(u.completion_tokens))
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta.content
            if delta:
                collected_len += len(delta)
                yield delta
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if real_usage is not None:
            p_tok, c_tok = real_usage
        else:
            p_tok = max(1, len(system_prompt + user_prompt) // 2)
            c_tok = max(1, collected_len // 2)
        self._emit_usage(p_tok, c_tok, elapsed_ms)

    async def complete_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        temperature: float | None = None,
        max_retries: int = 2,
    ) -> T:
        """强制返回符合 Pydantic Schema 的 JSON 对象，校验失败时携带错误自动重试。"""
        client = self._get_client()
        schema_str = json.dumps(response_model.model_json_schema(), ensure_ascii=False)
        full_system = (
            f"{system_prompt}\n\n"
            "你必须严格输出合法的 JSON 对象，不要包含额外解释文本。\n"
            f"输出必须完全符合以下 JSON Schema：\n{schema_str}"
        )
        messages: list[dict[str, str]] = [
            {"role": "system", "content": full_system},
            {"role": "user", "content": user_prompt},
        ]

        last_err: Exception | None = None
        for _ in range(max_retries + 1):
            t0 = time.perf_counter()
            resp = await client.chat.completions.create(
                model=self.settings.llm_model,
                temperature=self.settings.llm_temperature if temperature is None else temperature,
                response_format={"type": "json_object"},
                messages=messages,  # type: ignore[arg-type]
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            content = resp.choices[0].message.content or ""
            usage = resp.usage
            p_tok = (
                int(usage.prompt_tokens) if usage else max(1, len(full_system + user_prompt) // 2)
            )
            c_tok = int(usage.completion_tokens) if usage else max(1, len(content) // 2)
            self._emit_usage(p_tok, c_tok, elapsed_ms)
            try:
                json_text = _extract_json_text(content)
                data = json.loads(json_text)
                return response_model.model_validate(data)
            except (json.JSONDecodeError, ValidationError) as exc:
                last_err = exc
                messages.append({"role": "assistant", "content": content})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"你的 JSON 未通过校验，错误信息：{exc}\n"
                            "请修正后重新只输出合法的 JSON 对象。"
                        ),
                    }
                )
        raise ValueError(f"LLM structured output failed after retries: {last_err}") from last_err
