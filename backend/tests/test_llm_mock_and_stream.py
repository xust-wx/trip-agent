from __future__ import annotations

import pytest
from pydantic import BaseModel

from trip_agent.core import Settings
from trip_agent.llm import LLMUsage, MockLLMClient, create_llm_client
from trip_agent.schemas import EditPatch, POICandidate, TripIntent


class SimpleReply(BaseModel):
    city: str
    greeting: str


class CandidateListWrapper(BaseModel):
    candidates: list[POICandidate]


@pytest.mark.asyncio
async def test_create_llm_client_returns_mock_and_records_usage() -> None:
    usages: list[LLMUsage] = []
    client = create_llm_client(
        settings=Settings(llm_mode="mock"),
        on_usage=usages.append,
    )
    assert isinstance(client, MockLLMClient)

    intent = await client.complete_structured(
        system_prompt="意图解析",
        user_prompt="下周想从上海去杭州玩3天，预算3000，不吃辣",
        response_model=TripIntent,
    )
    assert intent.destination == "杭州"
    assert intent.origin_city == "上海"
    assert intent.days == 3
    assert "不吃辣" in intent.dietary_restrictions
    assert len(usages) == 1
    assert usages[0].total_tokens > 0


@pytest.mark.asyncio
async def test_mock_llm_stream_text_edit_patch_and_nested_candidates() -> None:
    client = create_llm_client(settings=Settings(llm_mode="mock"))
    chunks = [
        chunk
        async for chunk in client.stream_text(
            system_prompt="攻略合成",
            user_prompt="请生成杭州3日行程总结",
        )
    ]
    assert len(chunks) >= 2
    assert "杭州" in "".join(chunks)

    patch = await client.complete_structured(
        system_prompt="局部修改",
        user_prompt="第2天下午太累了改成室内，顺便把第2天晚饭换成火锅",
        response_model=EditPatch,
    )
    assert 2 in patch.target_days
    assert 2 in patch.indoor_only_days

    wrapped = await client.complete_structured(
        system_prompt="景点召回",
        user_prompt="推荐杭州核心景点",
        response_model=CandidateListWrapper,
    )
    assert len(wrapped.candidates) >= 3

    generic = await client.complete_structured(
        system_prompt="测试",
        user_prompt="返回北京问候语",
        response_model=SimpleReply,
    )
    assert generic.city != ""


@pytest.mark.asyncio
async def test_mock_llm_explicit_dates_clamping_and_vague_entry_b() -> None:
    client = create_llm_client(settings=Settings(llm_mode="mock"))

    explicit = await client.complete_structured(
        system_prompt="意图解析",
        user_prompt="12月6日去杭州玩3天",
        response_model=TripIntent,
    )
    assert explicit.destination == "杭州"
    assert explicit.raw_date_expr is not None and "12月6日" in explicit.raw_date_expr

    vague = await client.complete_structured(
        system_prompt="意图解析",
        user_prompt="近期想去海边玩20天，预算0元",
        response_model=TripIntent,
    )
    assert vague.destination is None
    assert vague.days == 14
    assert vague.budget_cny is None

    wrapped = await client.complete_structured(
        system_prompt="景点召回",
        user_prompt="推荐厦门景点",
        response_model=CandidateListWrapper,
    )
    assert all("机场" not in c.name and "站" not in c.name for c in wrapped.candidates)


@pytest.mark.asyncio
async def test_llm_protocol_optional_days_and_hhmm_bounds() -> None:
    from trip_agent.llm import LLMClientProtocol
    from trip_agent.schemas import hhmm_to_minutes

    client = create_llm_client(settings=Settings(llm_mode="mock"))
    assert isinstance(client, LLMClientProtocol)

    # 未明确天数时应保留 days=None 交给 HITL #1 补全
    intent_no_days = await client.complete_structured(
        system_prompt="意图解析",
        user_prompt="下周想去杭州看看西湖",
        response_model=TripIntent,
    )
    assert intent_no_days.destination == "杭州"
    assert intent_no_days.days is None

    with pytest.raises(ValueError):
        hhmm_to_minutes("24:30")
