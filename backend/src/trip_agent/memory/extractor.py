from __future__ import annotations

from typing import Any

from trip_agent.llm.client import LLMClientProtocol
from trip_agent.schemas.models import TripIntent, TripItinerary, UserPreferences
from trip_agent.storage.app_db import AppDatabase

_DEFAULT_TRAVELERS = "成人自由行"
_DEFAULT_PACE = "balanced"
_DEFAULT_TRANSPORT = "transit"

_PACE_CUES = (
    "relaxed",
    "轻松",
    "慢",
    "悠闲",
    "intensive",
    "紧凑",
    "特种兵",
    "balanced",
    "适中",
    "均衡",
)
_TRANSPORT_CUES = (
    "driving",
    "自驾",
    "打车",
    "开车",
    "网约车",
    "walking",
    "步行",
    "徒步",
    "transit",
    "地铁",
    "公交",
    "公共交通",
)
_TRAVELERS_CUES = (
    "亲子",
    "老人",
    "带娃",
    "情侣",
    "蜜月",
    "独行",
    "独自",
    "闺蜜",
    "家庭",
    "父母",
    _DEFAULT_TRAVELERS,
)
_BUDGET_SCOPE_CUES = ("人均", "per_person", "总预算")

_EXTRACTION_SYSTEM_PROMPT = (
    "你是旅行长期用户偏好提炼器。请仅基于用户已确认提交的原始需求与最终确认行程请求，"
    "提炼稳定、可复用的跨会话个人偏好（如常驻出发地、饮食忌口、出行节奏、偏好标签与避雷项）。"
    "严禁臆造未提及的限制，输出严格符合 UserPreferences 结构。"
)


def _dedupe_preserve_order(*groups: list[str]) -> list[str]:
    """合并多个字符串列表并保持首次出现顺序去重。"""
    seen: set[str] = set()
    result: list[str] = []
    for group in groups:
        for raw in group:
            item = raw.strip()
            if item and item not in seen:
                seen.add(item)
                result.append(item)
    return result


def _has_any_cue(raw_text: str, cues: tuple[str, ...]) -> bool:
    if not raw_text:
        return False
    lowered = raw_text.lower()
    return any(cue in lowered for cue in cues)


def merge_preferences_into_intent(
    intent: TripIntent,
    prefs: UserPreferences,
    raw_user_text: str = "",
) -> TripIntent:
    """将用户长期偏好无侵入合并到当前意图，绝不覆盖用户本轮显式表达。"""
    updates: dict[str, Any] = {}

    if not intent.origin_city and prefs.origin_city:
        updates["origin_city"] = prefs.origin_city

    if (
        intent.travelers == _DEFAULT_TRAVELERS
        and prefs.travelers
        and not _has_any_cue(raw_user_text, _TRAVELERS_CUES)
    ):
        updates["travelers"] = prefs.travelers

    if (
        intent.pace == _DEFAULT_PACE
        and prefs.pace is not None
        and not _has_any_cue(raw_user_text, _PACE_CUES)
    ):
        updates["pace"] = prefs.pace

    if (
        intent.transport_mode == _DEFAULT_TRANSPORT
        and prefs.transport_mode is not None
        and not _has_any_cue(raw_user_text, _TRANSPORT_CUES)
    ):
        updates["transport_mode"] = prefs.transport_mode

    if intent.budget_cny is None and prefs.budget_cny is not None and prefs.budget_cny > 0:
        updates["budget_cny"] = prefs.budget_cny
        if not _has_any_cue(raw_user_text, _BUDGET_SCOPE_CUES):
            updates["budget_scope"] = prefs.budget_scope

    updates["dietary_restrictions"] = _dedupe_preserve_order(
        intent.dietary_restrictions,
        prefs.dietary_restrictions,
    )
    updates["preferences"] = _dedupe_preserve_order(intent.preferences, prefs.preferences)
    updates["avoid"] = _dedupe_preserve_order(intent.avoid, prefs.avoid)

    return intent.model_copy(update=updates)


async def extract_and_save_preferences(
    user_id: str,
    confirmed_itinerary: TripItinerary,
    committed_user_messages: list[str],
    llm_client: LLMClientProtocol,
    app_db: AppDatabase,
) -> UserPreferences:
    """仅基于已提交需求与最终确认行程异步提炼长期偏好并落盘，隔离 HITL revise 临时话术。"""
    existing = await app_db.get_user_preferences(user_id)
    req = confirmed_itinerary.request

    committed_block = "\n".join(msg.strip() for msg in committed_user_messages if msg.strip())
    request_summary = (
        f"最终确认行程: 目的地={req.destination}, 出发地={req.origin_city or ''}, "
        f"天数={req.days}, 预算={req.budget_cny or ''}, 口径={req.budget_scope}, "
        f"人群={req.travelers}, 节奏={req.pace}, 交通={req.transport_mode}, "
        f"忌口={','.join(req.dietary_restrictions)}, 偏好={','.join(req.preferences)}, "
        f"避雷={','.join(req.avoid)}"
    )
    user_prompt = f"用户ID: {user_id}\n已提交需求:\n{committed_block}\n{request_summary}"

    extracted = await llm_client.complete_structured(
        system_prompt=_EXTRACTION_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        response_model=UserPreferences,
    )

    extracted_budget = (
        extracted.budget_cny
        if extracted.budget_cny is not None and extracted.budget_cny > 0
        else None
    )
    if req.budget_cny is not None:
        merged_budget: float | None = req.budget_cny
        merged_budget_scope = req.budget_scope
    elif extracted_budget is not None:
        merged_budget = extracted_budget
        merged_budget_scope = extracted.budget_scope
    else:
        merged_budget = existing.budget_cny
        merged_budget_scope = existing.budget_scope

    req_travelers = req.travelers if req.travelers and req.travelers != _DEFAULT_TRAVELERS else None
    req_pace = req.pace if req.pace != _DEFAULT_PACE else None
    req_transport = req.transport_mode if req.transport_mode != _DEFAULT_TRANSPORT else None

    updated = UserPreferences(
        user_id=user_id,
        origin_city=req.origin_city or extracted.origin_city or existing.origin_city,
        travelers=req_travelers or extracted.travelers or existing.travelers,
        pace=req_pace or extracted.pace or existing.pace or req.pace,
        budget_cny=merged_budget,
        budget_scope=merged_budget_scope,
        dietary_restrictions=_dedupe_preserve_order(
            existing.dietary_restrictions,
            req.dietary_restrictions,
            extracted.dietary_restrictions,
        ),
        preferences=_dedupe_preserve_order(
            existing.preferences,
            req.preferences,
            extracted.preferences,
        ),
        avoid=_dedupe_preserve_order(
            existing.avoid,
            req.avoid,
            extracted.avoid,
        ),
        transport_mode=(
            req_transport
            or extracted.transport_mode
            or existing.transport_mode
            or req.transport_mode
        ),
    )

    return await app_db.save_user_preferences(updated)
