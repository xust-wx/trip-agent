"""L2 End-to-End Auto-HITL Driver and Isolated Benchmark Runner."""

from __future__ import annotations

import copy
import datetime as dt
import inspect
import re
import sys
import tempfile
from collections import deque
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_SRC = REPO_ROOT / "backend" / "src"
EVAL_DIR = REPO_ROOT / "eval"
for _bootstrap_path in (BACKEND_SRC, EVAL_DIR):
    if str(_bootstrap_path) not in sys.path:
        sys.path.insert(0, str(_bootstrap_path))

from trip_agent.agent import (
    AGENT_STATE_MODELS,
    SessionRunResult,
    TripSessionRunner,
)
from trip_agent.core import Settings
from trip_agent.llm import create_llm_client
from trip_agent.observability import RunTraceSummary
from trip_agent.schemas import (
    POICandidate,
    ScheduledStop,
    TripIntent,
    TripItinerary,
    WeatherDay,
)
from trip_agent.storage import AppDatabase, open_sqlite_checkpointer
from trip_agent.tools import override_shanghai_today, shanghai_today

_PLACEHOLDER_RE = re.compile(r"\{\{(today(?:[+-]\d+)?|next_(?:monday|tuesday|friday))\}\}")
_DAY_OF_RE = re.compile(r"\{\{day_of:([^}]+)\}\}")
_WEEKDAY_MAP = {"monday": 0, "tuesday": 1, "friday": 4}
_RETURN_BUFFER_MIN = 90
_PACE_CAPACITY_MIN = {"relaxed": 330, "balanced": 420, "intensive": 510}


class HITLDriverStopError(RuntimeError):
    """Raised when AutoHITLDriver hits max_hitl_steps or exhausts scripted interrupts."""


def _next_strict_weekday(base: dt.date, target_weekday: int) -> dt.date:
    days_ahead = (target_weekday - base.weekday()) % 7 or 7
    return base + dt.timedelta(days=days_ahead)


def _resolve_placeholder_token(token: str, base: dt.date) -> str:
    if token == "today":
        return base.isoformat()
    if token.startswith("today+"):
        return (base + dt.timedelta(days=int(token[6:]))).isoformat()
    if token.startswith("today-"):
        return (base - dt.timedelta(days=int(token[6:]))).isoformat()
    if token.startswith("next_"):
        wd_name = token[5:]
        return _next_strict_weekday(base, _WEEKDAY_MAP[wd_name]).isoformat()
    return f"{{{{{token}}}}}"


def _resolve_node(node: Any, base: dt.date) -> Any:
    if isinstance(node, str):
        return _PLACEHOLDER_RE.sub(lambda m: _resolve_placeholder_token(m.group(1), base), node)
    if isinstance(node, list):
        return [_resolve_node(item, base) for item in node]
    if isinstance(node, dict):
        return {k: _resolve_node(v, base) for k, v in node.items()}
    return copy.deepcopy(node)


def resolve_case_placeholders(
    case_spec: dict[str, Any],
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Recursively resolve relative date placeholders without mutating ``case_spec``."""
    base = today or shanghai_today()
    resolved = _resolve_node(case_spec, base)
    return dict(resolved)


class L2CaseOutcome(BaseModel):
    """Structured per-case evaluation outcome for L2 end-to-end benchmarks."""

    case_id: str
    title: str
    city: str
    category: str
    mode: Literal["mock", "live"]
    live_eligible: bool = False
    passed: bool
    final_status: str
    interrupt_sequence: list[str] = Field(default_factory=list)
    hitl_steps: int = 0
    itinerary_grounded_rate: float | None = None
    recall_grounded_rate: float | None = None
    error_violation_count: int = 0
    warning_violation_count: int = 0
    error_violation_codes: list[str] = Field(default_factory=list)
    zero_violation: bool | None = None
    repair_rounds: int = 0
    total_transit_min: int | None = None
    avg_transit_per_stop_min: float | None = None
    edit_intent_fulfilled: bool | None = None
    edit_zero_regression: bool | None = None
    edit_frozen_days_preserved: bool | None = None
    zero_dup_llm_verified: bool | None = None
    restart_lineage_verified: bool | None = None
    out_of_scope_blocked: bool | None = None
    elapsed_ms: float = 0.0
    total_tokens: int = 0
    llm_calls: int = 0
    cache_hit_rate: float = 0.0
    parallel_speedup: float = 1.0
    data_sources: dict[str, Any] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


class L2CaseExecution(BaseModel):
    """Full execution envelope returning metrics outcome plus final artifacts."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    outcome: L2CaseOutcome
    final_itinerary: TripItinerary | None = None
    weather_days: list[WeatherDay] = Field(default_factory=list)
    final_response_text: str = ""


class AutoHITLDriver:
    """Consumes optional HITL1/HITL2 script queues and enforces step/exhaustion bounds."""

    def __init__(
        self,
        hitl1_scripts: list[dict[str, Any]] | None = None,
        hitl2_scripts: list[dict[str, Any]] | None = None,
        *,
        max_hitl_steps: int = 6,
        allow_default_confirm: bool = True,
    ) -> None:
        self._hitl1_queue: deque[dict[str, Any]] = deque(
            copy.deepcopy(s) for s in (hitl1_scripts or [])
        )
        self._hitl2_queue: deque[dict[str, Any]] = deque(
            copy.deepcopy(s) for s in (hitl2_scripts or [])
        )
        self._hitl1_had_scripts = bool(hitl1_scripts)
        self._hitl2_had_scripts = bool(hitl2_scripts)
        self.max_hitl_steps = max_hitl_steps
        self.allow_default_confirm = allow_default_confirm
        self.hitl_steps = 0

    def next_step(
        self,
        interrupt_type: str | None,
        interrupt_payload: dict[str, Any] | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """Return ``(via_chat, payload)`` for the active interrupt or raise on cap/exhaustion."""
        if self.hitl_steps >= self.max_hitl_steps:
            raise HITLDriverStopError(
                f"HITL loop aborted: max_hitl_steps={self.max_hitl_steps} reached"
            )

        kind = interrupt_type or "hitl2"
        payload_data = interrupt_payload or {}
        if kind == "hitl1":
            queue = self._hitl1_queue
            had_scripts = self._hitl1_had_scripts
        elif kind == "conflict":
            built = self._build_default_confirm(kind, payload_data)
            self.hitl_steps += 1
            return False, built
        else:
            queue = self._hitl2_queue
            had_scripts = self._hitl2_had_scripts

        if queue:
            script = dict(queue.popleft())
            via_chat = script.pop("via", "resume") == "chat"
            built = self._build_scripted_payload(kind, script, payload_data)
            self.hitl_steps += 1
            return via_chat, built

        if not self.allow_default_confirm or had_scripts:
            raise HITLDriverStopError(f"Scripted {kind} queue exhausted while still waiting_hitl")

        built = self._build_default_confirm(kind, payload_data)
        self.hitl_steps += 1
        return False, built

    def next_resume(
        self,
        interrupt_type: str | None,
        interrupt_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Produce a structured ``resume_payload`` dict for ``runner.resume_hitl``."""
        _, payload = self.next_step(interrupt_type, interrupt_payload)
        return payload

    @staticmethod
    def _build_default_confirm(kind: str, interrupt_payload: dict[str, Any]) -> dict[str, Any]:
        if kind == "hitl1":
            return {"action": "confirm"}
        if kind == "conflict":
            return {"action": "keep_as_is"}
        pois = list(interrupt_payload.get("pois") or [])
        resume: dict[str, Any] = {"action": "confirm"}
        if pois:
            resume["selected_poi_ids"] = [str(p["poi_id"]) for p in pois if p.get("poi_id")]
        return resume

    @staticmethod
    def _build_scripted_payload(
        kind: str,
        script: dict[str, Any],
        interrupt_payload: dict[str, Any],
    ) -> dict[str, Any]:
        if kind == "hitl1":
            return script

        max_pois = script.pop("max_pois", None)
        selected_names = script.pop("selected_poi_names", None)
        hotel_kw = script.pop("selected_hotel_keyword", None)
        action = script.get("action", "confirm")

        if action == "confirm":
            pois = list(interrupt_payload.get("pois") or [])
            if selected_names and "selected_poi_ids" not in script:
                wanted = [str(n).strip() for n in selected_names if str(n).strip()]
                matched_ids = [
                    str(p["poi_id"])
                    for p in pois
                    if p.get("poi_id")
                    and any(w == p.get("name") or w in str(p.get("name") or "") for w in wanted)
                ]
                if not matched_ids:
                    raise HITLDriverStopError(
                        f"selected_poi_names {wanted} matched no candidates in interrupt_payload"
                    )
                script["selected_poi_ids"] = matched_ids
            elif max_pois is not None and "selected_poi_ids" not in script:
                script["selected_poi_ids"] = [
                    str(p["poi_id"]) for p in pois[: int(max_pois)] if p.get("poi_id")
                ]
            elif "selected_poi_ids" not in script and not script.get("custom_pois") and pois:
                script["selected_poi_ids"] = [str(p["poi_id"]) for p in pois if p.get("poi_id")]

            if hotel_kw and "selected_hotel_id" not in script:
                hotels = list(interrupt_payload.get("hotels") or [])
                matched_hotel = next(
                    (
                        str(h["poi_id"])
                        for h in hotels
                        if h.get("poi_id") and str(hotel_kw) in str(h.get("name") or "")
                    ),
                    None,
                )
                if matched_hotel:
                    script["selected_hotel_id"] = matched_hotel

        return script


class _TraceAggregator:
    """Accumulates token, LLM call, cache, and speedup metrics across multi-turn runs."""

    def __init__(self) -> None:
        self.total_elapsed_ms: float = 0.0
        self.total_tokens: int = 0
        self.llm_calls: int = 0
        self.cache_hits: int = 0
        self.cache_misses: int = 0
        self.parallel_speedup: float = 1.0
        self.repair_rounds: int = 0
        self.data_sources: dict[str, Any] = {}

    def record(self, trace: RunTraceSummary | None) -> None:
        if trace is None:
            return
        self.total_elapsed_ms = round(self.total_elapsed_ms + trace.total_elapsed_ms, 2)
        self.total_tokens += trace.total_tokens
        self.llm_calls += trace.llm_calls
        self.cache_hits += trace.cache_hits_delta
        self.cache_misses += trace.cache_misses_delta
        self.parallel_speedup = max(self.parallel_speedup, trace.parallel_speedup)
        self.repair_rounds = max(self.repair_rounds, trace.repair_rounds)
        if trace.data_sources:
            self.data_sources = dict(trace.data_sources)

    @property
    def cache_hit_rate(self) -> float:
        total = self.cache_hits + self.cache_misses
        return round(self.cache_hits / total, 4) if total > 0 else 0.0


def _build_case_settings(
    *,
    mode: Literal["mock", "live"],
    live_amap_mode: Literal["auto", "mcp", "mock"],
    cache_db_path: Path,
    live_amap_concurrency: int = 1,
) -> Settings:
    if mode == "mock":
        return Settings(
            llm_mode="mock",
            amap_mode="mock",
            weather_mode="mock",
            search_mode="mock",
            cache_db_path=str(cache_db_path),
        )
    probe = Settings()
    if probe.effective_llm_mode != "live" or not create_llm_client(probe).is_configured:
        raise RuntimeError(
            "mode='live' requires effective_llm_mode == 'live' and a configured LLM API key "
            f"(got llm_mode={probe.llm_mode!r})"
        )
    return Settings(
        llm_mode="live",
        amap_mode=live_amap_mode,
        amap_max_concurrency=live_amap_concurrency,
        cache_db_path=str(cache_db_path),
    )


def _is_meal_stop(stop: ScheduledStop) -> bool:
    return stop.meal_slot is not None or stop.poi.category == "food"


def _stop_visit_min(stop: ScheduledStop) -> int:
    dur = stop.departure_minute - stop.arrival_minute - stop.wait_minute
    return dur if dur > 0 else stop.poi.suggested_duration_min


def _restaurant_text(stop: ScheduledStop) -> str:
    meta = stop.poi.raw_metadata or {}
    return " ".join(
        [stop.poi.name, str(meta.get("type") or ""), str(meta.get("tag") or "")]
    ).lower()


def _find_poi_day(itinerary: TripItinerary, poi_name: str) -> int | None:
    for day in itinerary.days:
        for stop in day.stops:
            if stop.poi.name == poi_name or poi_name in stop.poi.name:
                return day.day_index
    return None


def _require_poi_day(itinerary: TripItinerary, poi_name: str) -> int:
    day = _find_poi_day(itinerary, poi_name)
    if day is None:
        raise ValueError(
            f"Dynamic turn placeholder failed: POI '{poi_name}' not found in itinerary"
        )
    return day


def _resolve_dynamic_turn(
    turn: dict[str, Any],
    itinerary: TripItinerary | None,
) -> dict[str, Any]:
    if itinerary is None:
        return dict(turn)
    resolved = copy.deepcopy(turn)
    msg = str(resolved.get("message") or "")
    resolved["message"] = _DAY_OF_RE.sub(
        lambda m: str(_require_poi_day(itinerary, m.group(1))),
        msg,
    )

    raw_frozen = resolved.get("verify_frozen_untouched_days")
    if isinstance(raw_frozen, list):
        expanded: list[int] = []
        for item in raw_frozen:
            if isinstance(item, int):
                expanded.append(item)
            elif isinstance(item, str) and item.startswith("other_than:"):
                target_expr = item[len("other_than:") :]
                if target_expr.startswith("{{day_of:") and target_expr.endswith("}}"):
                    poi_name = target_expr[9:-2]
                    target_day = _require_poi_day(itinerary, poi_name)
                else:
                    target_day = int(target_expr)
                expanded.extend(d.day_index for d in itinerary.days if d.day_index != target_day)
        resolved["verify_frozen_untouched_days"] = expanded
    return resolved


def _evaluate_partial_edit(
    turn: dict[str, Any],
    pre_itinerary: TripItinerary,
    post_itinerary: TripItinerary | None,
) -> tuple[bool, bool, bool | None, list[str]]:
    notes: list[str] = []
    if post_itinerary is None:
        return False, False, None, ["partial_edit produced no itinerary"]

    frozen_ok: bool | None = None
    frozen_days = turn.get("verify_frozen_untouched_days") or []
    if frozen_days:
        frozen_ok = True
        pre_by_idx = {d.day_index: d for d in pre_itinerary.days}
        post_by_idx = {d.day_index: d for d in post_itinerary.days}
        for d_idx in frozen_days:
            d_pre = pre_by_idx.get(int(d_idx))
            d_post = post_by_idx.get(int(d_idx))
            if d_pre is None or d_post is None or d_pre.model_dump() != d_post.model_dump():
                frozen_ok = False
                notes.append(f"frozen day {d_idx} mutated")

    intent_ok = True
    edit_kind = turn.get("verify_edit_intent")
    hotel_order_ok = True
    if edit_kind == "lighter_day":
        cap = _PACE_CAPACITY_MIN["relaxed"]
        for d in post_itinerary.days:
            if d.day_index in frozen_days:
                continue
            scenic_min = sum(_stop_visit_min(s) for s in d.stops if not _is_meal_stop(s))
            if scenic_min > cap:
                intent_ok = False
                notes.append(f"day {d.day_index} scenic_min={scenic_min} > relaxed cap={cap}")
    elif edit_kind == "add_poi":
        added_name = str(turn.get("expected_added_name") or "")
        all_names = [s.poi.name for d in post_itinerary.days for s in d.stops]
        if added_name and not any(added_name in name for name in all_names):
            intent_ok = False
            notes.append(f"added POI '{added_name}' missing after partial_edit")
    elif edit_kind == "remove_poi":
        removed_name = str(turn.get("expected_removed_name") or "")
        all_names = [s.poi.name for d in post_itinerary.days for s in d.stops]
        if removed_name and any(removed_name in name for name in all_names):
            intent_ok = False
            notes.append(f"removed POI '{removed_name}' still present after partial_edit")
    elif edit_kind == "replace_hotel":
        kw = str(turn.get("expected_hotel_keyword") or "")
        anchor = post_itinerary.hotel_anchor
        if anchor is None or (kw and kw not in anchor.name):
            intent_ok = False
            notes.append(f"hotel_anchor={anchor.name if anchor else None} missing keyword '{kw}'")
        pre_scenic = [
            [s.poi.poi_id for s in d.stops if not _is_meal_stop(s)] for d in pre_itinerary.days
        ]
        post_scenic = [
            [s.poi.poi_id for s in d.stops if not _is_meal_stop(s)] for d in post_itinerary.days
        ]
        if pre_scenic != post_scenic:
            hotel_order_ok = False
            intent_ok = False
            notes.append("scenic stop order changed on replace_hotel")

    if frozen_ok is False:
        intent_ok = False

    post_errors = sum(1 for v in post_itinerary.violations if v.severity == "error")
    zero_regression = (
        post_errors == 0
        and post_itinerary.metrics.itinerary_grounded_rate == 1.0
        and (frozen_ok is not False)
        and hotel_order_ok
    )
    return intent_ok, zero_regression, frozen_ok, notes


async def _run_hitl_loop(
    *,
    runner: TripSessionRunner,
    user_id: str,
    res: SessionRunResult,
    driver: AutoHITLDriver,
    tracer_agg: _TraceAggregator,
    interrupt_sequence: list[str],
    verify_single_worker_revise: bool = False,
) -> tuple[SessionRunResult, bool, bool, bool | None]:
    """Drive HITL interrupts until completion/exit or driver stop.

    Returns ``(result, custom_poi_saw_error, custom_poi_zero_llm_ok, single_worker_ok)``.
    """
    custom_poi_saw_error = False
    custom_poi_zero_llm_ok = False
    single_worker_ok: bool | None = None
    last_had_custom_pois = False
    pre_revise_pools: tuple[list[str], list[str], list[str]] | None = None

    while res.status == "waiting_hitl":
        itype = res.interrupt_type or "unknown"
        interrupt_sequence.append(itype)
        payload = res.interrupt_payload or {}

        if last_had_custom_pois and itype == "hitl2" and payload.get("validation_errors"):
            custom_poi_saw_error = True
            custom_poi_zero_llm_ok = res.trace is not None and res.trace.llm_calls == 0

        if verify_single_worker_revise and pre_revise_pools is not None and itype == "hitl2":
            snap = await runner.checkpointer.aget_tuple(
                {"configurable": {"thread_id": res.thread_id}}
            )
            vals = snap.checkpoint["channel_values"] if snap else {}
            post_pois = [p.poi_id for p in (vals.get("poi_pool") or [])]
            post_hotels = [h.poi_id for h in (vals.get("hotel_pool") or [])]
            post_merge_cnt = int(vals.get("pool_merge_count") or 0)
            pre_pois, pre_hotels, _ = pre_revise_pools
            single_worker_ok = (
                post_pois == pre_pois and post_hotels == pre_hotels and post_merge_cnt == 2
            )
            pre_revise_pools = None

        via_chat, step_payload = driver.next_step(itype, payload)
        last_had_custom_pois = bool(step_payload.get("custom_pois"))

        if (
            verify_single_worker_revise
            and step_payload.get("action") == "revise"
            and itype == "hitl2"
        ):
            snap = await runner.checkpointer.aget_tuple(
                {"configurable": {"thread_id": res.thread_id}}
            )
            vals = snap.checkpoint["channel_values"] if snap else {}
            pre_revise_pools = (
                [p.poi_id for p in (vals.get("poi_pool") or [])],
                [h.poi_id for h in (vals.get("hotel_pool") or [])],
                [r.poi_id for r in (vals.get("restaurant_pool") or [])],
            )

        if via_chat:
            res = await runner.start_or_chat(
                user_id=user_id,
                thread_id=res.thread_id,
                message=str(step_payload.get("message") or ""),
            )
        else:
            res = await runner.resume_hitl(
                user_id=user_id,
                thread_id=res.thread_id,
                resume_payload=step_payload,
            )
        tracer_agg.record(res.trace)

    return res, custom_poi_saw_error, custom_poi_zero_llm_ok, single_worker_ok


async def _verify_restart_lineage(
    *,
    app_db: AppDatabase,
    ckpt: Any,
    user_id: str,
    parent_tid: str,
    parent_dest: str | None,
    child_res: SessionRunResult,
    turn: dict[str, Any],
) -> tuple[bool, list[str]]:
    notes: list[str] = []
    ok = True
    if child_res.thread_id == parent_tid or child_res.parent_thread_id != parent_tid:
        ok = False
        notes.append(
            f"restart lineage mismatch: thread={child_res.thread_id}, "
            f"parent_thread_id={child_res.parent_thread_id} != {parent_tid}"
        )

    old_trip = await app_db.get_trip_for_user(parent_tid, user_id=user_id)
    if (
        old_trip.status != "completed"
        or old_trip.latest_itinerary is None
        or (parent_dest and old_trip.latest_itinerary.request.destination != parent_dest)
    ):
        ok = False
        notes.append("parent trip itinerary was altered or lost during restart_trip")

    child_ckpt = await ckpt.aget_tuple({"configurable": {"thread_id": child_res.thread_id}})
    if child_ckpt is None:
        ok = False
        notes.append("missing child checkpoint after restart_trip")
    else:
        child_intent: TripIntent | None = child_ckpt.checkpoint["channel_values"].get("intent")
        exp_dest = turn.get("expected_new_destination")
        exp_days = turn.get("expected_new_days")
        exp_diet = turn.get("expected_inherited_dietary") or []
        if child_intent is None:
            ok = False
            notes.append("missing intent on child checkpoint")
        else:
            if exp_dest and child_intent.destination != exp_dest:
                ok = False
                notes.append(f"child dest={child_intent.destination} != {exp_dest}")
            if exp_days and child_intent.days != int(exp_days):
                ok = False
                notes.append(f"child days={child_intent.days} != {exp_days}")
            for tag in exp_diet:
                if tag not in child_intent.dietary_restrictions:
                    ok = False
                    notes.append(f"inherited dietary '{tag}' missing in child intent")

    return ok, notes


async def _check_assertions(
    *,
    assertions: dict[str, Any],
    res: SessionRunResult,
    runner: TripSessionRunner,
    ckpt_values: dict[str, Any],
    weather_days: list[WeatherDay],
    zero_dup_llm_verified: bool | None,
    edit_intent_fulfilled: bool | None,
    edit_zero_regression: bool | None,
    edit_frozen_days_preserved: bool | None,
    restart_lineage_verified: bool | None,
    out_of_scope_blocked: bool | None,
    single_worker_ok: bool | None,
) -> list[str]:
    failures: list[str] = []
    expected_status = assertions.get("expected_status", "completed")
    if res.status != expected_status:
        failures.append(f"final_status={res.status!r} != {expected_status!r}")

    if assertions.get("expect_out_of_scope_blocked"):
        if out_of_scope_blocked is not True:
            failures.append("expected foreign/out-of-scope interception")
        return failures

    itinerary = res.itinerary
    if itinerary is None:
        failures.append("expected non-null itinerary")
        return failures

    exp_dest = assertions.get("expected_destination")
    if exp_dest and itinerary.request.destination != exp_dest:
        failures.append(f"destination={itinerary.request.destination!r} != {exp_dest!r}")

    min_days = assertions.get("min_days")
    if min_days is not None and len(itinerary.days) < int(min_days):
        failures.append(f"days={len(itinerary.days)} < min_days={min_days}")
    max_days = assertions.get("max_days")
    if max_days is not None and len(itinerary.days) > int(max_days):
        failures.append(f"days={len(itinerary.days)} > max_days={max_days}")

    all_names = {s.poi.name for d in itinerary.days for s in d.stops}
    for req_name in assertions.get("must_contain_names", []):
        if req_name not in all_names:
            failures.append(f"missing required POI '{req_name}'")

    for day_str, excluded in (assertions.get("day_exclude_names") or {}).items():
        day_idx = int(day_str)
        day_plan = next((d for d in itinerary.days if d.day_index == day_idx), None)
        if day_plan is not None:
            day_names = {s.poi.name for s in day_plan.stops}
            for bad_name in excluded:
                if bad_name in day_names:
                    failures.append(f"day {day_idx} unexpectedly contains '{bad_name}'")

    max_scenic_min = assertions.get("max_day_scenic_min")
    if max_scenic_min is not None:
        for d in itinerary.days:
            scenic_min = sum(_stop_visit_min(s) for s in d.stops if not _is_meal_stop(s))
            if scenic_min > int(max_scenic_min):
                failures.append(f"day {d.day_index} scenic_min={scenic_min} > max={max_scenic_min}")

    bad_meal_subs = assertions.get("excluded_meal_substrings", [])
    if bad_meal_subs:
        for d in itinerary.days:
            for s in d.stops:
                if _is_meal_stop(s):
                    txt = _restaurant_text(s)
                    for sub in bad_meal_subs:
                        if sub.lower() in txt:
                            failures.append(f"meal '{s.poi.name}' violates dietary '{sub}'")

    error_codes = [v.code for v in itinerary.violations if v.severity == "error"]
    max_err = assertions.get("max_error_violations")
    if max_err is not None and len(error_codes) > int(max_err):
        failures.append(f"error_violations={error_codes} exceeds max={max_err}")

    if assertions.get("expect_infeasible_honest"):
        for exp_code in assertions.get("expected_error_codes", []):
            if exp_code not in error_codes:
                failures.append(f"missing expected honest infeasible code {exp_code}")
        if not res.response_text.strip():
            failures.append("empty response_text on infeasible itinerary")

    if assertions.get("verify_zero_dup_llm") and zero_dup_llm_verified is not True:
        failures.append("zero_dup_llm_verified failed")
    if edit_intent_fulfilled is False:
        failures.append("edit_intent_fulfilled is False")
    if edit_zero_regression is False:
        failures.append("edit_zero_regression is False")
    if edit_frozen_days_preserved is False:
        failures.append("edit_frozen_days_preserved is False")
    if restart_lineage_verified is False:
        failures.append("restart_lineage_verified is False")
    if assertions.get("verify_hitl2_single_worker_revise") and single_worker_ok is not True:
        failures.append("HITL2 single-worker revise mutated unaffected pools")

    if assertions.get("expect_low_weather_confidence"):
        date_windows = ckpt_values.get("date_windows") or []
        has_low_conf = any(
            getattr(w, "confidence", None) in ("medium", "climate_only") for w in date_windows
        ) or any(w.confidence in ("medium", "climate_only") for w in weather_days)
        if not has_low_conf and len(weather_days) >= itinerary.request.days:
            failures.append("expected low weather confidence or climate_only fallback")

    if assertions.get("verify_return_hub_cutoff"):
        req = itinerary.request
        if req.return_hub and req.return_departure_minute is not None and itinerary.days:
            hub_poi = await runner.map_service.ground_candidate(
                POICandidate(name=req.return_hub, category="other", suggested_duration_min=20),
                req.destination,
            )
            last_day = itinerary.days[-1]
            if hub_poi is not None and last_day.stops:
                cutoff = min(req.day_end_minute, req.return_departure_minute - _RETURN_BUFFER_MIN)
                last_stop = last_day.stops[-1]
                leg = await runner.map_service.get_route(
                    last_stop.poi.location,
                    hub_poi.location,
                    req.transport_mode,
                    req.destination,
                )
                if last_stop.departure_minute + leg.duration_min > cutoff:
                    failures.append(
                        f"return arrival {last_stop.departure_minute + leg.duration_min} "
                        f"> cutoff {cutoff}"
                    )

    return failures


async def _close_runner_resources(runner: TripSessionRunner) -> None:
    if hasattr(runner, "aclose"):
        await runner.aclose()
    provider = getattr(runner.map_service, "provider", None)
    aclose = getattr(provider, "aclose", None)
    if callable(aclose):
        maybe = aclose()
        if inspect.isawaitable(maybe):
            await maybe


async def run_l2_case(
    case_spec: dict[str, Any],
    *,
    mode: Literal["mock", "live"] = "mock",
    live_amap_mode: Literal["auto", "mcp", "mock"] = "auto",
    live_amap_concurrency: int = 1,
    max_hitl_steps: int = 6,
    today: dt.date | None = None,
) -> L2CaseExecution:
    """Execute a single L2 benchmark case inside an isolated temporary SQLite workspace."""
    with override_shanghai_today(today):
        resolved = resolve_case_placeholders(case_spec, today=today)
        case_id = str(resolved.get("id") or "L2-UNKNOWN")
        title = str(resolved.get("title") or case_id)
        city = str(resolved.get("city") or "")
        category = str(resolved.get("category") or "general")
        live_eligible = bool(resolved.get("live_eligible", False))
        assertions: dict[str, Any] = dict(resolved.get("assertions") or {})

        with tempfile.TemporaryDirectory(prefix="trip_l2_") as tmp_dir_str:
            tmp_path = Path(tmp_dir_str)
            settings = _build_case_settings(
                mode=mode,
                live_amap_mode=live_amap_mode,
                cache_db_path=tmp_path / "cache.db",
                live_amap_concurrency=live_amap_concurrency,
            )
            app_db = AppDatabase(tmp_path / "app.db")
            await app_db.initialize()
            user_id = f"l2_{case_id}_{uuid4().hex[:8]}"

            async with open_sqlite_checkpointer(
                tmp_path / "checkpoints.db",
                extra_models=AGENT_STATE_MODELS,
            ) as ckpt:
                runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)
                try:
                    return await _execute_case_with_runner(
                        resolved=resolved,
                        assertions=assertions,
                        case_id=case_id,
                        title=title,
                        city=city,
                        category=category,
                        mode=mode,
                        live_eligible=live_eligible,
                        max_hitl_steps=max_hitl_steps,
                        user_id=user_id,
                        runner=runner,
                        app_db=app_db,
                        ckpt=ckpt,
                    )
                finally:
                    await _close_runner_resources(runner)


async def _execute_case_with_runner(
    *,
    resolved: dict[str, Any],
    assertions: dict[str, Any],
    case_id: str,
    title: str,
    city: str,
    category: str,
    mode: Literal["mock", "live"],
    live_eligible: bool,
    max_hitl_steps: int,
    user_id: str,
    runner: TripSessionRunner,
    app_db: AppDatabase,
    ckpt: Any,
) -> L2CaseExecution:
    tracer_agg = _TraceAggregator()
    interrupt_sequence: list[str] = []
    notes: list[str] = []

    driver = AutoHITLDriver(
        hitl1_scripts=resolved.get("hitl1_scripts"),
        hitl2_scripts=resolved.get("hitl2_scripts"),
        max_hitl_steps=max_hitl_steps,
    )

    seed_raw = resolved.get("mock_seed_intent") if mode == "mock" else None
    if seed_raw is not None:
        prepared = await runner.prepare_chat_run(user_id=user_id)
        res = await runner.execute_prepared_chat_run(
            prepared=prepared,
            user_id=user_id,
            message=str(resolved["initial_message"]),
            seed_intent=TripIntent.model_validate(seed_raw),
        )
    else:
        res = await runner.start_or_chat(
            user_id=user_id,
            message=str(resolved["initial_message"]),
        )
    tracer_agg.record(res.trace)

    verify_sw = bool(assertions.get("verify_hitl2_single_worker_revise"))
    aborted_reason: str | None = None
    saw_custom_err = False
    custom_zero_llm = False
    single_worker_ok: bool | None = None

    try:
        res, saw_custom_err, custom_zero_llm, single_worker_ok = await _run_hitl_loop(
            runner=runner,
            user_id=user_id,
            res=res,
            driver=driver,
            tracer_agg=tracer_agg,
            interrupt_sequence=interrupt_sequence,
            verify_single_worker_revise=verify_sw,
        )
    except HITLDriverStopError as exc:
        aborted_reason = str(exc)
        notes.append(aborted_reason)

    edit_intent_ok: bool | None = None
    edit_zero_reg: bool | None = None
    edit_frozen_ok: bool | None = None
    restart_ok: bool | None = None

    if aborted_reason is None:
        for raw_turn in resolved.get("follow_up_turns") or []:
            try:
                turn = _resolve_dynamic_turn(raw_turn, res.itinerary)
            except ValueError as exc:
                aborted_reason = str(exc)
                notes.append(aborted_reason)
                break
            turn_type = turn.get("turn_type")
            pre_itinerary = res.itinerary
            parent_tid = res.thread_id
            parent_dest = pre_itinerary.request.destination if pre_itinerary else None

            res = await runner.start_or_chat(
                user_id=user_id,
                thread_id=res.thread_id,
                message=str(turn["message"]),
            )
            tracer_agg.record(res.trace)

            if turn_type == "restart_trip" and turn.get("verify_restart_lineage"):
                r_ok, r_notes = await _verify_restart_lineage(
                    app_db=app_db,
                    ckpt=ckpt,
                    user_id=user_id,
                    parent_tid=parent_tid,
                    parent_dest=parent_dest,
                    child_res=res,
                    turn=turn,
                )
                restart_ok = r_ok if restart_ok is None else (restart_ok and r_ok)
                notes.extend(r_notes)

            if res.status == "waiting_hitl":
                remaining_steps = max(0, max_hitl_steps - driver.hitl_steps)
                child_driver = AutoHITLDriver(
                    hitl1_scripts=turn.get("hitl1_scripts"),
                    hitl2_scripts=turn.get("hitl2_scripts"),
                    max_hitl_steps=remaining_steps,
                )
                try:
                    res, _, _, _ = await _run_hitl_loop(
                        runner=runner,
                        user_id=user_id,
                        res=res,
                        driver=child_driver,
                        tracer_agg=tracer_agg,
                        interrupt_sequence=interrupt_sequence,
                    )
                except HITLDriverStopError as exc:
                    aborted_reason = str(exc)
                    notes.append(aborted_reason)
                    break
                finally:
                    driver.hitl_steps += child_driver.hitl_steps

            if turn_type == "partial_edit" and pre_itinerary is not None:
                i_ok, z_ok, f_ok, e_notes = _evaluate_partial_edit(
                    turn, pre_itinerary, res.itinerary
                )
                edit_intent_ok = i_ok if edit_intent_ok is None else (edit_intent_ok and i_ok)
                edit_zero_reg = z_ok if edit_zero_reg is None else (edit_zero_reg and z_ok)
                if f_ok is not None:
                    edit_frozen_ok = f_ok if edit_frozen_ok is None else (edit_frozen_ok and f_ok)
                notes.extend(e_notes)

    ckpt_tuple = await ckpt.aget_tuple({"configurable": {"thread_id": res.thread_id}})
    ckpt_values = ckpt_tuple.checkpoint["channel_values"] if ckpt_tuple else {}

    zero_dup_llm_verified: bool | None = None
    if assertions.get("verify_zero_dup_llm"):
        zero_dup_llm_verified = saw_custom_err and custom_zero_llm

    out_of_scope_blocked: bool | None = None
    if assertions.get("expect_out_of_scope_blocked"):
        out_of_scope_blocked = (
            res.status == "completed"
            and res.itinerary is None
            and ("国内" in res.response_text or "暂不支持" in res.response_text)
        )

    itinerary = res.itinerary
    weather_days = list(
        itinerary.weather if itinerary is not None else (ckpt_values.get("weather_days") or [])
    )
    error_codes = (
        [v.code for v in itinerary.violations if v.severity == "error"]
        if itinerary is not None
        else []
    )
    warning_count = (
        sum(1 for v in itinerary.violations if v.severity == "warning")
        if itinerary is not None
        else 0
    )

    if aborted_reason is None:
        assertion_failures = await _check_assertions(
            assertions=assertions,
            res=res,
            runner=runner,
            ckpt_values=ckpt_values,
            weather_days=weather_days,
            zero_dup_llm_verified=zero_dup_llm_verified,
            edit_intent_fulfilled=edit_intent_ok,
            edit_zero_regression=edit_zero_reg,
            edit_frozen_days_preserved=edit_frozen_ok,
            restart_lineage_verified=restart_ok,
            out_of_scope_blocked=out_of_scope_blocked,
            single_worker_ok=single_worker_ok,
        )
        notes.extend(assertion_failures)
        passed = len(assertion_failures) == 0
    else:
        passed = False

    outcome = L2CaseOutcome(
        case_id=case_id,
        title=title,
        city=city,
        category=category,
        mode=mode,
        live_eligible=live_eligible,
        passed=passed,
        final_status=res.status,
        interrupt_sequence=interrupt_sequence,
        hitl_steps=driver.hitl_steps,
        itinerary_grounded_rate=(
            itinerary.metrics.itinerary_grounded_rate if itinerary is not None else None
        ),
        recall_grounded_rate=itinerary.metrics.poi_grounded_rate if itinerary is not None else None,
        error_violation_count=len(error_codes),
        warning_violation_count=warning_count,
        error_violation_codes=error_codes,
        zero_violation=(len(error_codes) == 0) if itinerary is not None else None,
        repair_rounds=int(ckpt_values.get("repair_rounds") or tracer_agg.repair_rounds),
        total_transit_min=itinerary.metrics.total_transit_min if itinerary is not None else None,
        avg_transit_per_stop_min=(
            itinerary.metrics.avg_transit_per_stop_min if itinerary is not None else None
        ),
        edit_intent_fulfilled=edit_intent_ok,
        edit_zero_regression=edit_zero_reg,
        edit_frozen_days_preserved=edit_frozen_ok,
        zero_dup_llm_verified=zero_dup_llm_verified,
        restart_lineage_verified=restart_ok,
        out_of_scope_blocked=out_of_scope_blocked,
        elapsed_ms=tracer_agg.total_elapsed_ms,
        total_tokens=tracer_agg.total_tokens,
        llm_calls=tracer_agg.llm_calls,
        cache_hit_rate=tracer_agg.cache_hit_rate,
        parallel_speedup=tracer_agg.parallel_speedup,
        data_sources=tracer_agg.data_sources,
        notes=notes,
    )
    return L2CaseExecution(
        outcome=outcome,
        final_itinerary=itinerary,
        weather_days=weather_days,
        final_response_text=res.response_text,
    )
