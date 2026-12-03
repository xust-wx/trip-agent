from __future__ import annotations

import json
import re
from typing import TypeVar

from openai import AsyncOpenAI
from pydantic import BaseModel, ValidationError

from trip_agent.core.config import Settings, get_settings

T = TypeVar("T", bound=BaseModel)

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def _extract_json_text(raw: str) -> str:
    text = raw.strip()
    match = _JSON_BLOCK_RE.search(text)
    if match:
        return match.group(1).strip()
    return text


class LLMClient:
    """OpenAI 兼容异步客户端，默认面向 DeepSeek，提供强类型 Structured Output。"""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._client: AsyncOpenAI | None = None

    @property
    def is_configured(self) -> bool:
        key = self.settings.llm_api_key.strip()
        return bool(key) and key != "your_deepseek_api_key_here"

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

    async def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> str:
        client = self._get_client()
        resp = await client.chat.completions.create(
            model=self.settings.llm_model,
            temperature=self.settings.llm_temperature if temperature is None else temperature,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        return (resp.choices[0].message.content or "").strip()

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
            resp = await client.chat.completions.create(
                model=self.settings.llm_model,
                temperature=self.settings.llm_temperature if temperature is None else temperature,
                response_format={"type": "json_object"},
                messages=messages,  # type: ignore[arg-type]
            )
            content = resp.choices[0].message.content or ""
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
