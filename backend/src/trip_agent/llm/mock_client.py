from __future__ import annotations

import re
import types
from collections.abc import AsyncIterator
from typing import Any, Literal, TypeVar, Union, get_args, get_origin

from pydantic import BaseModel

from trip_agent.core.config import Settings, get_settings
from trip_agent.llm.client import LLMClient, LLMClientProtocol, LLMUsage, UsageCallback
from trip_agent.mcp_client.mock_data import MOCK_POIS
from trip_agent.schemas import EditPatch, POICandidate, TripIntent, UserPreferences

T = TypeVar("T", bound=BaseModel)

# 注：刻意保留 Mock 地图未收录城市“大理”与境外城市“东京/曼谷”，以便离线测试路由拦截分支
_CITIES = ("北京", "杭州", "成都", "西安", "厦门", "上海", "大理", "东京", "曼谷")
_VAGUE_DEST_WORDS = (
    "哪里",
    "哪儿",
    "什么",
    "海边",
    "暖和",
    "南方",
    "北方",
    "周边",
    "推荐",
    "地方",
    "城市",
    "国内",
    "古镇",
    "山里",
)
_ORIGIN_RE = re.compile(r"从([\u4e00-\u9fa5]{2,5}?)(?:出发|去|到|飞)")
_DEST_RE = re.compile(r"(?:去|到|前往)([\u4e00-\u9fa5]{2,5}?)(?:玩|游|旅|待|\d|$|[，,。 ])")
_DAYS_RE = re.compile(r"(\d+)\s*天")
_BUDGET_RE = re.compile(r"预算\s*(\d+(?:\.\d+)?)")
_DAY_IDX_RE = re.compile(r"第\s*(\d+)\s*天")
_EXPLICIT_DATE_EXPR_RE = re.compile(
    r"\d{4}-\d{1,2}-\d{1,2}(?:\s*(?:到|至|-|~)\s*\d{4}-\d{1,2}-\d{1,2})?"
    r"|(?:\d{4}年)?\d{1,2}月\d{1,2}[日号]?(?:\s*(?:到|至|-|~)\s*(?:\d{4}年)?(?:\d{1,2}月)?\d{1,2}[日号]?)?"
)


def _detect_city(text: str, default: str = "杭州") -> str:
    for city in _CITIES:
        if city in text:
            return city
    return default


def _build_default_value(annotation: Any, prompt: str) -> Any:
    """根据类型注解递归合成最小合法测试值，支持任意自定义 Pydantic 模型。"""
    origin = get_origin(annotation)
    args = get_args(annotation)

    if origin in (Union, types.UnionType):
        non_none = [a for a in args if a is not type(None)]
        return _build_default_value(non_none[0], prompt) if non_none else None

    if origin is Literal:
        return args[0]

    if origin is list:
        elem_type = args[0] if args else str
        if elem_type is POICandidate:
            city = _detect_city(prompt, default="杭州")
            raw_list = MOCK_POIS.get(city, MOCK_POIS["杭州"])
            scenics = [
                p
                for p in raw_list
                if "住宿" not in p["type"] and "餐饮" not in p["type"] and "交通" not in p["type"]
            ]
            return [
                POICandidate(
                    name=item["name"],
                    category="museum" if "博物馆" in item["type"] else "scenic",
                    suggested_duration_min=120,
                    estimated_cost_cny=float(item.get("cost") or 0.0),
                    priority=5 if idx == 0 else 4,
                )
                for idx, item in enumerate(scenics[:5])
            ]
        if isinstance(elem_type, type) and issubclass(elem_type, BaseModel):
            return [_build_model_instance(elem_type, prompt)]
        return []

    if origin is dict:
        return {}

    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _build_model_instance(annotation, prompt)

    if annotation is str:
        return _detect_city(prompt, default="北京")
    if annotation is int:
        return 1
    if annotation is float:
        return 1.0
    if annotation is bool:
        return False
    return "mock"


def _build_model_instance(model_cls: type[T], prompt: str) -> T:
    data: dict[str, Any] = {}
    for field_name, field_info in model_cls.model_fields.items():
        if not field_info.is_required():
            # 对列表类的默认空字段，若内部是 POICandidate 则主动填充候选
            ann = field_info.annotation
            if get_origin(ann) is list and get_args(ann) == (POICandidate,):
                data[field_name] = _build_default_value(ann, prompt)
            continue
        data[field_name] = _build_default_value(field_info.annotation, prompt)
    return model_cls.model_validate(data)


class MockLLMClient:
    """确定性离线 LLM 客户端：零 API 费用覆盖结构化解析与流式生成。"""

    is_configured: bool = True

    def __init__(
        self,
        settings: Settings | None = None,
        on_usage: UsageCallback | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.on_usage = on_usage

    def _emit_mock_usage(self, prompt_text: str, completion_text: str) -> None:
        if self.on_usage is None:
            return
        p_tok = max(8, len(prompt_text) // 2)
        c_tok = max(8, len(completion_text) // 2)
        self.on_usage(
            LLMUsage(
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=p_tok + c_tok,
                elapsed_ms=2.5,
                model="mock-llm",
            )
        )

    async def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> str:
        city = _detect_city(user_prompt, default="杭州")
        reply = (
            f"已为你完成{city}精选行程规划：兼顾真实开放时间窗、就近口碑餐饮与舒适住宿锚点，"
            "避开跨城折返与闭馆风险。"
        )
        self._emit_mock_usage(system_prompt + user_prompt, reply)
        return reply

    async def stream_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        city = _detect_city(user_prompt, default="杭州")
        segments = [
            f"### {city}定制行程总览\n",
            "- 已按真实路网耗时与营业时间窗完成时空最优排程；\n",
            "- 每日午晚餐已就近匹配高分口碑餐厅，并核验预约与避坑要点。",
        ]
        full_text = "".join(segments)
        for seg in segments:
            yield seg
        self._emit_mock_usage(system_prompt + user_prompt, full_text)

    async def complete_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        temperature: float | None = None,
        max_retries: int = 2,
    ) -> T:
        text = user_prompt.strip()
        if response_model is TripIntent:
            result: BaseModel = self._parse_mock_intent(text)
        elif response_model is EditPatch:
            result = self._parse_mock_patch(text)
        elif response_model is UserPreferences:
            result = UserPreferences(
                user_id="mock-user",
                origin_city=self._extract_origin(text),
                dietary_restrictions=self._extract_dietary(text),
            )
        else:
            result = _build_model_instance(response_model, text)

        self._emit_mock_usage(system_prompt + text, result.model_dump_json())
        return result  # type: ignore[return-value]

    @staticmethod
    def _extract_origin(text: str) -> str | None:
        m = _ORIGIN_RE.search(text)
        return m.group(1) if m else None

    @staticmethod
    def _extract_dietary(text: str) -> list[str]:
        tags: list[str] = []
        for kw in ("不吃辣", "微辣", "清真", "素食", "不吃海鲜", "火锅"):
            if kw in text:
                tags.append(kw)
        return tags

    def _parse_mock_intent(self, text: str) -> TripIntent:
        origin = self._extract_origin(text)
        dest_match = _DEST_RE.search(text)
        dest: str | None = dest_match.group(1) if dest_match else None
        if dest and any(vw in dest for vw in _VAGUE_DEST_WORDS):
            dest = None
        if dest is None and "推荐" not in text:
            for c in _CITIES:
                if c in text and c != origin:
                    dest = c
                    break

        days_match = _DAYS_RE.search(text)
        days = max(1, min(14, int(days_match.group(1)))) if days_match else None
        budget_match = _BUDGET_RE.search(text)
        raw_budget = float(budget_match.group(1)) if budget_match else None
        budget = raw_budget if (raw_budget is not None and raw_budget > 0) else None
        budget_scope: Literal["total", "per_person"] = "per_person" if "人均" in text else "total"
        explicit_m = _EXPLICIT_DATE_EXPR_RE.search(text)
        raw_date: str | None = explicit_m.group(0) if explicit_m else None
        if raw_date is None:
            for expr in (
                "下周末",
                "这周末",
                "本周末",
                "周末",
                "下周",
                "本周",
                "这周",
                "今天",
                "明天",
                "后天",
                "元旦",
                "近期",
                "最近",
            ):
                if expr in text:
                    raw_date = expr
                    break

        return TripIntent(
            destination=dest,
            days=days,
            raw_date_expr=raw_date,
            origin_city=origin,
            budget_cny=budget,
            budget_scope=budget_scope,
            dietary_restrictions=self._extract_dietary(text),
            pace="relaxed" if ("老人" in text or "轻松" in text or "亲子" in text) else "balanced",
        )

    @staticmethod
    def _parse_mock_patch(text: str) -> EditPatch:
        day_nums = [int(x) for x in _DAY_IDX_RE.findall(text)]
        if not day_nums and "第二天" in text:
            day_nums = [2]
        elif not day_nums and "第一天" in text:
            day_nums = [1]
        indoor_days = list(day_nums) if ("室内" in text or "下雨" in text) else []
        meal_override = "火锅" if "火锅" in text else ("本地特色" if "特色" in text else None)
        pace_override: Literal["relaxed", "balanced", "intensive"] | None = (
            "relaxed" if ("累" in text or "轻松" in text) else None
        )
        return EditPatch(
            target_days=day_nums or [1],
            indoor_only_days=indoor_days,
            meal_preference_override=meal_override,
            pace_override=pace_override,
        )


def create_llm_client(
    settings: Settings | None = None,
    on_usage: UsageCallback | None = None,
) -> LLMClientProtocol:
    """按有效 LLM 模式创建真实或确定性离线客户端。"""
    resolved = settings or get_settings()
    if resolved.effective_llm_mode == "live":
        return LLMClient(settings=resolved, on_usage=on_usage)
    return MockLLMClient(settings=resolved, on_usage=on_usage)
