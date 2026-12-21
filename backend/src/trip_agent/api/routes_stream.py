from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query
from fastapi.responses import StreamingResponse

from trip_agent.api.deps import ContainerDep, CurrentUserId
from trip_agent.api.run_manager import RunNotFoundError
from trip_agent.api.schemas import (
    CancelRunResponse,
    ChatStreamRequest,
    ResumeStreamRequest,
    RunEventDTO,
    RunEventsResponse,
)

router = APIRouter(prefix="/api/v1/trips", tags=["trips"])


def _build_sse_response(
    stream: AsyncIterator[str],
    *,
    thread_id: str,
    run_id: str,
) -> StreamingResponse:
    """封装标准 SSE 响应流与禁缓冲/身份追踪响应头。"""
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "X-Thread-Id": thread_id,
            "X-Run-Id": run_id,
        },
    )


@router.post("/chat/stream")
async def chat_stream(
    body: ChatStreamRequest,
    user_id: CurrentUserId,
    container: ContainerDep,
) -> StreamingResponse:
    """在建流前完成鉴权、归属校验与原子抢锁，随后返回实时规划 SSE 流。"""
    if container.quota_guard is not None:
        container.quota_guard.check_allowed()
    prepared, stream = await container.run_manager.start_chat_stream(
        user_id=user_id,
        message=body.message,
        thread_id=body.thread_id,
    )
    return _build_sse_response(
        stream,
        thread_id=prepared.thread_id,
        run_id=prepared.run_id,
    )


@router.post("/{thread_id}/resume/stream")
async def resume_stream(
    thread_id: str,
    body: ResumeStreamRequest,
    user_id: CurrentUserId,
    container: ContainerDep,
) -> StreamingResponse:
    """在建流前校验 HITL 挂起态与原子抢锁，随后恢复后台任务并返回 SSE 流。"""
    if container.quota_guard is not None:
        container.quota_guard.check_allowed()
    prepared, stream = await container.run_manager.start_resume_stream(
        user_id=user_id,
        thread_id=thread_id,
        resume_payload=body.to_resume_payload(),
    )
    return _build_sse_response(
        stream,
        thread_id=prepared.thread_id,
        run_id=prepared.run_id,
    )


@router.get(
    "/{thread_id}/runs/{run_id}/events",
    response_model=None,
    responses={200: {"model": RunEventsResponse}},
)
async def get_run_events(
    thread_id: str,
    run_id: str,
    user_id: CurrentUserId,
    container: ContainerDep,
    after: Annotated[int, Query(ge=0)] = 0,
    output_format: Annotated[Literal["auto", "sse", "json"], Query(alias="format")] = "auto",
    accept: Annotated[str | None, Header(alias="Accept")] = None,
) -> RunEventsResponse | StreamingResponse:
    """按 seq 增量补拉指定运行事件，支持 JSON 列表或断点续接 SSE 实时流。"""
    want_sse = output_format == "sse" or (
        output_format == "auto" and "text/event-stream" in (accept or "").lower()
    )
    if want_sse:
        stream = await container.run_manager.stream_run_events(
            user_id=user_id,
            thread_id=thread_id,
            run_id=run_id,
            after_seq=after,
        )
        return _build_sse_response(stream, thread_id=thread_id, run_id=run_id)

    await container.app_db.get_trip_for_user(thread_id, user_id)
    if not container.run_manager.is_run_active(thread_id, run_id):
        has_run = await container.app_db.has_run_for_thread(thread_id, run_id, user_id)
        if not has_run:
            raise RunNotFoundError(f"Run '{run_id}' not found for trip '{thread_id}'")

    records = await container.app_db.list_run_events(
        run_id,
        after_seq=after,
        thread_id=thread_id,
        user_id=user_id,
    )
    last_seq = records[-1].seq if records else after
    return RunEventsResponse(
        thread_id=thread_id,
        run_id=run_id,
        events=[RunEventDTO.from_record(rec) for rec in records],
        last_seq=last_seq,
    )


@router.post("/{thread_id}/runs/{run_id}/cancel", response_model=CancelRunResponse)
async def cancel_run(
    thread_id: str,
    run_id: str,
    user_id: CurrentUserId,
    container: ContainerDep,
) -> CancelRunResponse:
    """校验归属并中止活跃规划运行，等待锁释放后幂等返回当前状态。"""
    result = await container.run_manager.cancel_run(
        user_id=user_id,
        thread_id=thread_id,
        run_id=run_id,
    )
    return CancelRunResponse.model_validate(result)
