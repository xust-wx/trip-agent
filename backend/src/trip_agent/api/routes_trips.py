from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Query

from trip_agent.agent import build_logistics_advice
from trip_agent.api.deps import ContainerDep, CurrentUserId
from trip_agent.api.schemas import (
    DeleteTripResponse,
    PendingInterruptDTO,
    QuickEditRequest,
    QuickEditResponse,
    RefreshSummaryResponse,
    RestoreItineraryRequest,
    RestoreItineraryResponse,
    TripDetailResponse,
    TripListResponse,
    TripMessageDTO,
    TripSummaryDTO,
    TripTracesResponse,
    UpdateOriginRequest,
    UpdateOriginResponse,
)
from trip_agent.optimizer import apply_quick_edit
from trip_agent.schemas import LogisticsAdvice
from trip_agent.storage import delete_trip_everywhere

router = APIRouter(prefix="/api/v1/trips", tags=["trips"])


@router.get("", response_model=TripListResponse)
async def list_trips(
    user_id: CurrentUserId,
    container: ContainerDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> TripListResponse:
    """按更新时间倒序列出当前用户的全部历史行程。"""
    records = await container.app_db.list_trips_for_user(
        user_id, limit=limit, exclude_empty_shells=True
    )
    items = [TripSummaryDTO.from_record(rec) for rec in records]
    return TripListResponse(items=items, total=len(items))


@router.get("/{thread_id}", response_model=TripDetailResponse)
async def get_trip_detail(
    thread_id: str,
    user_id: CurrentUserId,
    container: ContainerDep,
) -> TripDetailResponse:
    """校验归属并恢复指定行程的完整会话详情、挂起中断、历史消息与最新方案。"""
    trip = await container.app_db.get_trip_for_user(thread_id, user_id)
    snapshot = await container.runner.inspect_thread_snapshot(user_id, thread_id)
    latest_run_id = await container.app_db.get_latest_run_id(thread_id, user_id)

    pending_raw = snapshot.get("pending_interrupt")
    pending_interrupt = (
        PendingInterruptDTO.model_validate(pending_raw) if pending_raw is not None else None
    )

    stored_messages = await container.app_db.list_trip_messages(thread_id, user_id)
    if stored_messages:
        messages = [
            TripMessageDTO(
                role=rec.role if rec.role in ("user", "assistant", "system") else "assistant",  # type: ignore[arg-type]
                content=rec.content,
            )
            for rec in stored_messages
        ]
    else:
        messages = [
            TripMessageDTO(role="user", content=msg)
            for msg in snapshot.get("committed_user_messages", [])
        ]
        response_text = str(snapshot.get("response_text") or "").strip()
        if response_text and pending_interrupt is None:
            messages.append(TripMessageDTO(role="assistant", content=response_text))

    # 优先采用 app_db 中持久化的最新行程快照，确保 PATCH /origin 等增量修改立即可见
    itinerary = trip.latest_itinerary or snapshot.get("itinerary")
    undo_count = await container.app_db.count_undo_snapshots(thread_id)
    return TripDetailResponse(
        thread_id=trip.thread_id,
        parent_thread_id=trip.parent_thread_id,
        title=trip.title,
        destination=trip.destination,
        status=trip.status,
        active_run_id=trip.active_run_id,
        latest_run_id=latest_run_id,
        pending_interrupt=pending_interrupt,
        messages=messages,
        itinerary=itinerary,
        undo_count=undo_count,
        created_at=trip.created_at,
        updated_at=trip.updated_at,
    )


@router.delete("/{thread_id}", response_model=DeleteTripResponse)
@router.post("/{thread_id}/delete", response_model=DeleteTripResponse)
async def delete_trip(
    thread_id: str,
    user_id: CurrentUserId,
    container: ContainerDep,
) -> DeleteTripResponse:
    """校验归属后中止关联活跃任务，并级联清理 app.db 与 checkpoints.db 数据（支持 POST 别名）。"""
    await container.app_db.get_trip_for_user(thread_id, user_id)
    invalidate_fn = getattr(container.runner, "invalidate_prefetch", None)
    if callable(invalidate_fn):
        invalidate_fn(thread_id)
    await container.run_manager.cancel_active_for_thread(user_id=user_id, thread_id=thread_id)
    await delete_trip_everywhere(container.app_db, container.checkpointer, thread_id, user_id)
    return DeleteTripResponse(deleted=True, thread_id=thread_id)


@router.patch("/{thread_id}/origin", response_model=UpdateOriginResponse)
@router.post("/{thread_id}/origin", response_model=UpdateOriginResponse)
async def update_trip_origin(
    thread_id: str,
    body: UpdateOriginRequest,
    user_id: CurrentUserId,
    container: ContainerDep,
) -> UpdateOriginResponse:
    """原子短锁保护下更新行程出发城市、重算城际大交通并同步双库与用户偏好（支持 POST 别名）。"""
    trip = await container.app_db.get_trip_for_user(thread_id, user_id)
    prev_status = trip.status
    lock_run_id = await container.app_db.acquire_run_lock(thread_id, user_id=user_id)

    clean_origin = body.origin_city
    updated_req = None
    updated_itinerary = None
    logistics = LogisticsAdvice(origin_city=clean_origin)
    lock_released = False

    try:
        if trip.latest_itinerary is not None:
            base_itin = trip.latest_itinerary
            logistics = await build_logistics_advice(
                city=base_itin.request.destination,
                origin_city=clean_origin,
                traveler_count=base_itin.request.traveler_count,
                map_service=container.runner.map_service,
            )
            updated_req = base_itin.request.model_copy(update={"origin_city": clean_origin})
            updated_itinerary = base_itin.model_copy(
                update={"request": updated_req, "logistics": logistics}
            )
            await container.runner.sync_origin_to_checkpoint(
                thread_id,
                updated_request=updated_req,
                updated_itinerary=updated_itinerary,
                logistics=logistics,
            )
        elif trip.destination:
            logistics = await build_logistics_advice(
                city=trip.destination,
                origin_city=clean_origin,
                traveler_count=1,
                map_service=container.runner.map_service,
            )
            await container.runner.sync_origin_to_checkpoint(
                thread_id,
                logistics=logistics,
            )

        await container.app_db.release_run_lock(
            thread_id,
            lock_run_id,
            final_status=prev_status,
            latest_itinerary=updated_itinerary,
        )
        lock_released = True
    finally:
        if not lock_released:
            await container.app_db.release_run_lock(
                thread_id,
                lock_run_id,
                final_status=prev_status,
            )

    if body.save_to_preferences:
        prefs = await container.app_db.get_user_preferences(user_id)
        updated_prefs = prefs.model_copy(update={"origin_city": clean_origin})
        await container.app_db.save_user_preferences(updated_prefs)

    return UpdateOriginResponse(
        thread_id=thread_id,
        origin_city=clean_origin,
        logistics=logistics,
        itinerary=updated_itinerary,
    )


@router.post("/{thread_id}/quick-edit", response_model=QuickEditResponse)
async def quick_edit_trip(
    thread_id: str,
    body: QuickEditRequest,
    user_id: CurrentUserId,
    container: ContainerDep,
) -> QuickEditResponse:
    """零 LLM 极速微调：直接执行确定性站点调整或双方案切换并同步双库。"""
    trip = await container.app_db.get_trip_for_user(thread_id, user_id)
    if trip.latest_itinerary is None:
        raise HTTPException(status_code=400, detail="Trip has no generated itinerary yet")
    prev_status = trip.status
    lock_run_id = await container.app_db.acquire_run_lock(thread_id, user_id=user_id)
    lock_released = False
    try:
        pools = await container.runner.get_thread_pools(thread_id)
        poi_pool = list(pools.get("poi_pool") or [])
        poi_by_id = {p.poi_id: p for p in poi_pool}
        recall_order_ids = list(pools.get("raw_recall_poi_order") or [])
        recall_order_pois = [poi_by_id[pid] for pid in recall_order_ids if pid in poi_by_id]
        outcome = await apply_quick_edit(
            itinerary=trip.latest_itinerary,
            action=body.action,
            map_service=container.runner.map_service,
            day_index=body.day_index,
            poi_id=body.poi_id,
            direction=body.direction,
            pace_target=body.pace_target,
            poi_pool=poi_pool,
            restaurant_pool=list(pools.get("restaurant_pool") or []),
            weather_days=list(pools.get("weather_days") or []),
            return_hub_poi=pools.get("return_hub_poi"),
            recall_order_pois=recall_order_pois or None,
            total_candidates=int(pools.get("total_candidates") or 0) or None,
        )
        if outcome.changed:
            await container.app_db.push_undo_snapshot(thread_id, trip.latest_itinerary)
            await container.runner.sync_itinerary_to_checkpoint(
                thread_id,
                updated_itinerary=outcome.itinerary,
                updated_request=outcome.itinerary.request,
            )
            await container.app_db.release_run_lock(
                thread_id,
                lock_run_id,
                final_status=prev_status,
                latest_itinerary=outcome.itinerary,
            )
        else:
            await container.app_db.release_run_lock(
                thread_id,
                lock_run_id,
                final_status=prev_status,
            )
        lock_released = True
        return QuickEditResponse(
            thread_id=thread_id,
            action=outcome.action,
            changed=outcome.changed,
            summary=outcome.summary,
            affected_days=outcome.affected_days,
            elapsed_ms=outcome.elapsed_ms,
            summary_stale=outcome.changed,
            itinerary=outcome.itinerary,
        )
    finally:
        if not lock_released:
            await container.app_db.release_run_lock(
                thread_id,
                lock_run_id,
                final_status=prev_status,
            )


@router.post("/{thread_id}/restore", response_model=RestoreItineraryResponse)
async def restore_trip_itinerary(
    thread_id: str,
    user_id: CurrentUserId,
    container: ContainerDep,
    _body: Annotated[RestoreItineraryRequest | None, Body()] = None,
) -> RestoreItineraryResponse:
    """一键撤销：仅从服务端可信撤销栈出栈并原子同步 app.db 与 checkpoints.db。"""
    trip = await container.app_db.get_trip_for_user(thread_id, user_id)
    prev_status = trip.status
    lock_run_id = await container.app_db.acquire_run_lock(thread_id, user_id=user_id)
    lock_released = False
    try:
        snapshot, remaining = await container.app_db.pop_undo_snapshot(thread_id)
        if snapshot is None:
            raise HTTPException(status_code=400, detail="No undo snapshot available")
        await container.runner.sync_itinerary_to_checkpoint(
            thread_id,
            updated_itinerary=snapshot,
            updated_request=snapshot.request,
        )
        await container.app_db.release_run_lock(
            thread_id,
            lock_run_id,
            final_status=prev_status,
            latest_itinerary=snapshot,
        )
        lock_released = True
        return RestoreItineraryResponse(
            thread_id=thread_id,
            restored=True,
            itinerary=snapshot,
            remaining_undo_count=remaining,
        )
    finally:
        if not lock_released:
            await container.app_db.release_run_lock(
                thread_id,
                lock_run_id,
                final_status=prev_status,
            )


@router.post("/{thread_id}/refresh-summary", response_model=RefreshSummaryResponse)
async def refresh_trip_summary(
    thread_id: str,
    user_id: CurrentUserId,
    container: ContainerDep,
) -> RefreshSummaryResponse:
    """按需刷新当前行程的手账笔录文案（接入每日配额守卫）。"""
    trip = await container.app_db.get_trip_for_user(thread_id, user_id)
    if trip.latest_itinerary is None:
        raise HTTPException(status_code=400, detail="Trip has no generated itinerary yet")
    if container.quota_guard is not None:
        container.quota_guard.check_allowed()
    prev_status = trip.status
    lock_run_id = await container.app_db.acquire_run_lock(thread_id, user_id=user_id)
    lock_released = False
    try:
        updated = await container.runner.refresh_itinerary_summary(
            thread_id,
            trip.latest_itinerary,
        )
        await container.app_db.release_run_lock(
            thread_id,
            lock_run_id,
            final_status=prev_status,
            latest_itinerary=updated,
        )
        lock_released = True
        return RefreshSummaryResponse(
            thread_id=thread_id,
            summary_markdown=updated.summary_markdown,
            itinerary=updated,
        )
    finally:
        if not lock_released:
            await container.app_db.release_run_lock(
                thread_id,
                lock_run_id,
                final_status=prev_status,
            )


@router.get("/{thread_id}/traces", response_model=TripTracesResponse)
async def get_trip_traces(
    thread_id: str,
    user_id: CurrentUserId,
    container: ContainerDep,
) -> TripTracesResponse:
    """校验归属后返回行程全链路观测 Trace 与时空优化基线对比数据。"""
    trip = await container.app_db.get_trip_for_user(thread_id, user_id)
    traces = await container.app_db.list_run_traces(thread_id, user_id)
    itinerary_metrics = trip.latest_itinerary.metrics if trip.latest_itinerary is not None else None
    baseline_comparison = list(itinerary_metrics.baselines) if itinerary_metrics is not None else []
    return TripTracesResponse(
        thread_id=thread_id,
        traces=traces,
        baseline_comparison=baseline_comparison,
        itinerary_metrics=itinerary_metrics,
    )
