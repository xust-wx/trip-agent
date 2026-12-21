"""L2 End-to-End LangGraph + Auto-HITL Benchmark Runner & Exit-Criteria Gate CLI."""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import inspect
import json
import math
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Literal

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_SRC = REPO_ROOT / "backend" / "src"
EVAL_DIR = REPO_ROOT / "eval"
for _bootstrap_path in (BACKEND_SRC, EVAL_DIR):
    if str(_bootstrap_path) not in sys.path:
        sys.path.insert(0, str(_bootstrap_path))

from l2_baselines import (
    PairwiseJudgeResult,
    PureLLMComparisonResult,
    evaluate_with_judge,
    run_pure_llm_comparison,
)
from l2_driver import L2CaseExecution, L2CaseOutcome, run_l2_case

from trip_agent.core import Settings
from trip_agent.llm import create_llm_client
from trip_agent.mcp_client import MapService
from trip_agent.tools import override_shanghai_today

DEFAULT_L2_CASES_PATH = EVAL_DIR / "l2_cases.json"
_WINDOWS_ABS_PATH_RE = re.compile(r"[a-zA-Z]:\\")


def _sanitize_path_for_report(path: Path) -> str:
    """Return a repo-relative POSIX path when inside ``REPO_ROOT``, else a bare filename."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        text = resolved.name or "cases.json"
        return _WINDOWS_ABS_PATH_RE.sub("", text)


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    pos = (pct / 100.0) * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return round(ordered[lo], 2)
    frac = pos - lo
    return round(ordered[lo] * (1.0 - frac) + ordered[hi] * frac, 2)


def _avg_or_none(values: list[float], digits: int) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), digits)


def _validate_live_mode(probe: Settings) -> None:
    """Fail fast when ``--mode live`` is requested without live LLM configuration."""
    if probe.effective_llm_mode != "live" or not create_llm_client(probe).is_configured:
        raise RuntimeError(
            "mode='live' requires effective_llm_mode == 'live' and a configured LLM API key "
            f"(got llm_mode={probe.llm_mode!r}, effective_llm_mode={probe.effective_llm_mode!r}). "
            "Refusing to fall back silently to mock."
        )


def _load_and_filter_cases(
    cases_path: Path,
    *,
    case_ids: list[str] | None,
    live_subset_only: bool,
    limit: int | None,
) -> list[dict[str, Any]]:
    raw_doc = json.loads(cases_path.resolve().read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = list(raw_doc.get("cases", []))

    if case_ids is not None:
        wanted = {cid.strip() for cid in case_ids if cid.strip()}
        cases = [c for c in cases if c.get("id") in wanted]
    if live_subset_only:
        cases = [c for c in cases if c.get("live_eligible")]
    if limit is not None:
        cases = cases[: max(0, limit)]
    return cases


async def _close_map_provider(map_service: MapService) -> None:
    provider = getattr(map_service, "provider", None)
    aclose = getattr(provider, "aclose", None)
    if callable(aclose):
        maybe = aclose()
        if inspect.isawaitable(maybe):
            await maybe


async def _run_case_safely(
    case_spec: dict[str, Any],
    *,
    mode: Literal["mock", "live"],
    live_amap_mode: Literal["auto", "mcp", "mock"],
    live_amap_concurrency: int = 1,
    today: dt.date | None,
) -> L2CaseExecution:
    try:
        return await run_l2_case(
            case_spec,
            mode=mode,
            live_amap_mode=live_amap_mode,
            live_amap_concurrency=live_amap_concurrency,
            today=today,
        )
    except Exception as exc:  # noqa: BLE001
        fallback = L2CaseOutcome(
            case_id=str(case_spec.get("id") or "L2-UNKNOWN"),
            title=str(case_spec.get("title") or "Unknown"),
            city=str(case_spec.get("city") or ""),
            category=str(case_spec.get("category") or "general"),
            mode=mode,
            live_eligible=bool(case_spec.get("live_eligible", False)),
            passed=False,
            final_status="error",
            notes=[f"runner_error: {exc}"],
        )
        return L2CaseExecution(outcome=fallback)


async def _run_optional_baselines(
    exec_res: L2CaseExecution,
    *,
    mode: Literal["mock", "live"],
    live_amap_mode: Literal["auto", "mcp", "mock"],
    live_amap_concurrency: int = 1,
    do_compare: bool,
    enable_judge: bool,
    seed: int,
) -> tuple[PureLLMComparisonResult | None, PairwiseJudgeResult | None]:
    if (not do_compare and not enable_judge) or exec_res.final_itinerary is None:
        return None, None

    simulated = mode == "mock"
    with tempfile.TemporaryDirectory(prefix="trip_l2_cmp_") as tmp_dir:
        cache_db = Path(tmp_dir) / "cache.db"
        if simulated:
            cmp_settings = Settings(
                llm_mode="mock",
                amap_mode="mock",
                weather_mode="mock",
                search_mode="mock",
                cache_db_path=str(cache_db),
            )
        else:
            cmp_settings = Settings(
                llm_mode="live",
                amap_mode=live_amap_mode,
                amap_max_concurrency=live_amap_concurrency,
                cache_db_path=str(cache_db),
            )

        llm_client = create_llm_client(cmp_settings)
        map_service = MapService(settings=cmp_settings)

        try:
            await map_service.cache.initialize()
            pure_comp = await run_pure_llm_comparison(
                exec_res.final_itinerary.request,
                exec_res.final_itinerary,
                llm_client=llm_client,
                map_service=map_service,
                weather=exec_res.weather_days,
                simulated=simulated,
            )

            judge_res: PairwiseJudgeResult | None = None
            if enable_judge:
                pure_summary = (
                    pure_comp.pure_summary_text
                    if pure_comp.status == "ok" and pure_comp.pure_summary_text
                    else f"Pure LLM comparison failed: {pure_comp.error}"
                )
                judge_res = await evaluate_with_judge(
                    exec_res.final_itinerary.request,
                    exec_res.final_itinerary,
                    pure_summary,
                    llm_client=llm_client,
                    simulated=simulated,
                    seed=seed,
                )

            return (pure_comp if do_compare else None), judge_res
        finally:
            await _close_map_provider(map_service)


def _is_feasible_case(case_spec: dict[str, Any], outcome: L2CaseOutcome) -> bool:
    assertions = case_spec.get("assertions") or {}
    is_infeasible = bool(assertions.get("expect_infeasible_honest")) or (
        case_spec.get("feasible") is False
    )
    is_out_of_scope = bool(assertions.get("expect_out_of_scope_blocked")) or (
        outcome.out_of_scope_blocked is not None
    )
    return (not is_infeasible) and (not is_out_of_scope)


def _is_edit_case(case_spec: dict[str, Any], outcome: L2CaseOutcome) -> bool:
    if outcome.edit_intent_fulfilled is not None:
        return True
    turns = case_spec.get("follow_up_turns") or []
    return any(t.get("turn_type") == "partial_edit" for t in turns)


def _summarize_outcomes(
    pairs: list[tuple[dict[str, Any], L2CaseOutcome]],
) -> dict[str, Any]:
    outcomes = [outcome for _, outcome in pairs]
    total_cases = len(outcomes)
    passed_cases = sum(1 for o in outcomes if o.passed)
    failed_cases = total_cases - passed_cases
    pass_rate = round(passed_cases / total_cases, 4) if total_cases > 0 else 0.0

    itinerary_rates = [
        float(o.itinerary_grounded_rate) for o in outcomes if o.itinerary_grounded_rate is not None
    ]
    recall_rates = [
        float(o.recall_grounded_rate) for o in outcomes if o.recall_grounded_rate is not None
    ]

    feasible_outcomes = [o for spec, o in pairs if _is_feasible_case(spec, o)]
    feasible_cases = len(feasible_outcomes)
    feasible_zero_rate = (
        round(
            sum(1 for o in feasible_outcomes if o.zero_violation is True) / feasible_cases,
            4,
        )
        if feasible_cases > 0
        else None
    )

    edit_outcomes = [o for spec, o in pairs if _is_edit_case(spec, o)]
    edit_cases = len(edit_outcomes)
    edit_intent_rate = (
        round(
            sum(1 for o in edit_outcomes if o.edit_intent_fulfilled is True) / edit_cases,
            4,
        )
        if edit_cases > 0
        else None
    )
    edit_zero_reg_rate = (
        round(
            sum(1 for o in edit_outcomes if o.edit_zero_regression is True) / edit_cases,
            4,
        )
        if edit_cases > 0
        else None
    )
    frozen_outcomes = [o for o in edit_outcomes if o.edit_frozen_days_preserved is not None]
    edit_frozen_rate = (
        round(
            sum(1 for o in frozen_outcomes if o.edit_frozen_days_preserved is True)
            / len(frozen_outcomes),
            4,
        )
        if frozen_outcomes
        else None
    )

    zero_dup_checked = [
        o
        for spec, o in pairs
        if o.zero_dup_llm_verified is not None
        or (spec.get("assertions") or {}).get("verify_zero_dup_llm")
    ]
    zero_dup_ok: bool | None = (
        all(o.zero_dup_llm_verified is True for o in zero_dup_checked) if zero_dup_checked else None
    )

    restart_checked = [
        o
        for spec, o in pairs
        if o.restart_lineage_verified is not None
        or any(t.get("verify_restart_lineage") for t in (spec.get("follow_up_turns") or []))
    ]
    restart_ok: bool | None = (
        all(o.restart_lineage_verified is True for o in restart_checked)
        if restart_checked
        else None
    )

    oos_checked = [
        o
        for spec, o in pairs
        if o.out_of_scope_blocked is not None
        or (spec.get("assertions") or {}).get("expect_out_of_scope_blocked")
    ]
    oos_ok: bool | None = (
        all(o.out_of_scope_blocked is True for o in oos_checked) if oos_checked else None
    )

    latencies = [float(o.elapsed_ms) for o in outcomes]
    return {
        "total_cases": total_cases,
        "passed_cases": passed_cases,
        "failed_cases": failed_cases,
        "pass_rate": pass_rate,
        "cities_covered": sorted({o.city for o in outcomes if o.city}),
        "itinerary_grounded_rate": _avg_or_none(itinerary_rates, 4),
        "recall_grounded_rate": _avg_or_none(recall_rates, 4),
        "feasible_cases": feasible_cases,
        "feasible_zero_violation_rate": feasible_zero_rate,
        "edit_cases": edit_cases,
        "edit_intent_fulfillment_rate": edit_intent_rate,
        "edit_zero_regression_rate": edit_zero_reg_rate,
        "edit_frozen_days_preserved_rate": edit_frozen_rate,
        "zero_dup_llm_verified": zero_dup_ok,
        "restart_lineage_verified": restart_ok,
        "out_of_scope_blocked": oos_ok,
        "avg_elapsed_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        "p95_elapsed_ms": _percentile(latencies, 95.0),
        "max_elapsed_ms": round(max(latencies), 2) if latencies else 0.0,
        "total_tokens": sum(o.total_tokens for o in outcomes),
        "avg_cache_hit_rate": (
            round(sum(o.cache_hit_rate for o in outcomes) / len(outcomes), 4) if outcomes else 0.0
        ),
        "avg_parallel_speedup": (
            round(sum(o.parallel_speedup for o in outcomes) / len(outcomes), 2) if outcomes else 1.0
        ),
    }


def _summarize_pure_llm(
    results: list[PureLLMComparisonResult],
    *,
    simulated: bool,
) -> dict[str, Any]:
    ok_results = [r for r in results if r.status == "ok"]
    hallucinations = [
        float(r.hallucination_rate) for r in ok_results if r.hallucination_rate is not None
    ]
    grounded_rates = [float(r.grounded_rate) for r in ok_results if r.grounded_rate is not None]
    pure_zero = [
        1.0 if r.pure_zero_violation else 0.0
        for r in ok_results
        if r.pure_zero_violation is not None
    ]
    pure_per_stop = [
        float(r.pure_avg_transit_per_stop_min)
        for r in ok_results
        if r.pure_avg_transit_per_stop_min is not None
    ]
    ta_per_stop = [
        float(r.tripagent_avg_transit_per_stop_min)
        for r in ok_results
        if r.tripagent_avg_transit_per_stop_min is not None
    ]
    same_set_saved = [
        float(r.same_set_transit_saved_pct)
        for r in ok_results
        if r.same_set_poi_count > 0 and r.same_set_transit_saved_pct is not None
    ]
    eliminated = [
        int(r.same_set_violations_eliminated)
        for r in ok_results
        if r.same_set_violations_eliminated is not None
    ]

    return {
        "simulated": simulated,
        "compared_cases": len(results),
        "ok_cases": len(ok_results),
        "error_cases": len(results) - len(ok_results),
        "avg_hallucination_rate": _avg_or_none(hallucinations, 4),
        "avg_grounded_rate": _avg_or_none(grounded_rates, 4),
        "pure_zero_violation_rate": _avg_or_none(pure_zero, 4),
        "avg_pure_transit_per_stop_min": _avg_or_none(pure_per_stop, 2),
        "avg_tripagent_transit_per_stop_min": _avg_or_none(ta_per_stop, 2),
        "same_set_cases": len(same_set_saved),
        "avg_same_set_transit_saved_pct": _avg_or_none(same_set_saved, 2),
        "total_same_set_violations_eliminated": sum(eliminated),
    }


def _summarize_judge(
    results: list[PairwiseJudgeResult],
    *,
    simulated: bool,
) -> dict[str, Any]:
    ok_results = [r for r in results if r.status == "ok"]
    ta_scores = [float(r.tripagent.overall) for r in ok_results if r.tripagent is not None]
    pure_scores = [float(r.pure_llm.overall) for r in ok_results if r.pure_llm is not None]
    return {
        "simulated": simulated,
        "judged_cases": len(results),
        "ok_cases": len(ok_results),
        "tripagent_wins": sum(1 for r in ok_results if r.winner == "tripagent"),
        "pure_llm_wins": sum(1 for r in ok_results if r.winner == "pure_llm"),
        "ties": sum(1 for r in ok_results if r.winner == "tie"),
        "avg_tripagent_overall": _avg_or_none(ta_scores, 2),
        "avg_pure_llm_overall": _avg_or_none(pure_scores, 2),
    }


def _collect_data_sources(outcomes: list[L2CaseOutcome]) -> dict[str, list[str]]:
    observed: dict[str, set[str]] = {}
    for outcome in outcomes:
        for key, value in (outcome.data_sources or {}).items():
            observed.setdefault(str(key), set()).add(str(value))
    return {key: sorted(vals) for key, vals in sorted(observed.items())}


async def run_l2_evaluation(
    cases_path: Path = DEFAULT_L2_CASES_PATH,
    *,
    mode: Literal["mock", "live"] = "mock",
    case_ids: list[str] | None = None,
    limit: int | None = None,
    live_subset_only: bool = False,
    live_amap_mode: Literal["auto", "mcp", "mock"] = "auto",
    live_amap_concurrency: int = 1,
    case_delay_seconds: float = 1.5,
    compare_pure_llm: bool | None = None,
    enable_judge: bool = False,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Execute the L2 end-to-end benchmark suite and optional Pure LLM / Judge comparisons."""
    probe = Settings()
    if mode == "live":
        _validate_live_mode(probe)

    do_compare = (mode == "live") if compare_pure_llm is None else compare_pure_llm
    effective_delay = max(0.0, float(case_delay_seconds)) if mode == "live" else 0.0
    cases = _load_and_filter_cases(
        cases_path,
        case_ids=case_ids,
        live_subset_only=live_subset_only,
        limit=limit,
    )

    pairs: list[tuple[dict[str, Any], L2CaseOutcome]] = []
    pure_results: list[PureLLMComparisonResult] = []
    judge_results: list[PairwiseJudgeResult] = []
    case_records: list[dict[str, Any]] = []

    with override_shanghai_today(today):
        for idx, case_spec in enumerate(cases):
            exec_res = await _run_case_safely(
                case_spec,
                mode=mode,
                live_amap_mode=live_amap_mode,
                live_amap_concurrency=live_amap_concurrency,
                today=today,
            )
            if (
                effective_delay > 0.0
                and (do_compare or enable_judge)
                and exec_res.final_itinerary is not None
            ):
                await asyncio.sleep(effective_delay)

            pure_comp, judge_res = await _run_optional_baselines(
                exec_res,
                mode=mode,
                live_amap_mode=live_amap_mode,
                live_amap_concurrency=live_amap_concurrency,
                do_compare=do_compare,
                enable_judge=enable_judge,
                seed=idx,
            )

            pairs.append((case_spec, exec_res.outcome))
            record = exec_res.outcome.model_dump()
            if pure_comp is not None:
                pure_results.append(pure_comp)
                record["pure_llm"] = pure_comp.model_dump()
            if judge_res is not None:
                judge_results.append(judge_res)
                record["judge"] = judge_res.model_dump()
            case_records.append(record)

            if effective_delay > 0.0 and idx < len(cases) - 1:
                await asyncio.sleep(effective_delay)

    simulated = mode == "mock"
    summary = _summarize_outcomes(pairs)
    pure_summary = _summarize_pure_llm(pure_results, simulated=simulated) if do_compare else None
    judge_summary = _summarize_judge(judge_results, simulated=simulated) if enable_judge else None

    metadata = {
        "mode": mode,
        "live_amap_mode": live_amap_mode,
        "cases_path": _sanitize_path_for_report(cases_path),
        "generated_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "llm_model": probe.llm_model if mode == "live" else "mock",
        "data_sources_observed": _collect_data_sources([o for _, o in pairs]),
        "compare_pure_llm": do_compare,
        "enable_judge": enable_judge,
        "simulated": simulated,
    }

    return {
        "metadata": metadata,
        "summary": summary,
        "pure_llm_summary": pure_summary,
        "judge_summary": judge_summary,
        "cases": case_records,
    }


def check_l2_gates(report: dict[str, Any]) -> list[str]:
    """Validate Phase 5 exit criteria against ``report['summary']``."""
    s = report.get("summary") or {}
    failures: list[str] = []
    total_cases = int(s.get("total_cases") or 0)

    if total_cases == 0:
        return ["total_cases == 0: no L2 cases executed"]

    if s.get("pass_rate") != 1.0:
        failures.append(f"pass_rate={s.get('pass_rate')} != 1.0")

    grounded = s.get("itinerary_grounded_rate")
    if total_cases >= 20:
        if grounded != 1.0:
            failures.append(f"itinerary_grounded_rate={grounded} != 1.0")
        if (s.get("feasible_zero_violation_rate") or 0.0) < 0.95:
            failures.append(
                f"feasible_zero_violation_rate={s.get('feasible_zero_violation_rate')} < 0.95"
            )
        if (s.get("edit_intent_fulfillment_rate") or 0.0) < 0.95:
            failures.append(
                f"edit_intent_fulfillment_rate={s.get('edit_intent_fulfillment_rate')} < 0.95"
            )
        if (s.get("edit_zero_regression_rate") or 0.0) < 0.95:
            failures.append(
                f"edit_zero_regression_rate={s.get('edit_zero_regression_rate')} < 0.95"
            )
        if s.get("zero_dup_llm_verified") is not True:
            failures.append("zero_dup_llm_verified is not True")
        if s.get("restart_lineage_verified") is not True:
            failures.append("restart_lineage_verified is not True")
        if s.get("out_of_scope_blocked") is not True:
            failures.append("out_of_scope_blocked is not True")
    elif grounded is not None and grounded != 1.0:
        failures.append(f"itinerary_grounded_rate={grounded} != 1.0")

    return failures


def _fmt_pct(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "N/A"
    return f"{value:.{digits}%}"


def _fmt_bool(value: bool | None) -> str:
    if value is None:
        return "N/A"
    return "True" if value else "False"


def _escape_md_cell(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().replace("|", "\\|")


def _format_special_check_cell(case: dict[str, Any]) -> str:
    parts: list[str] = []
    if case.get("edit_intent_fulfilled") is not None:
        edit_ok = case["edit_intent_fulfilled"] and case.get("edit_zero_regression")
        frozen = case.get("edit_frozen_days_preserved")
        suffix = "/frozen" if frozen is True else ("/unfrozen!" if frozen is False else "")
        parts.append(f"edit:{'OK' if edit_ok else 'FAIL'}{suffix}")
    if case.get("restart_lineage_verified") is not None:
        parts.append(f"lineage:{'OK' if case['restart_lineage_verified'] else 'FAIL'}")
    if case.get("out_of_scope_blocked") is not None:
        parts.append(f"block:{'OK' if case['out_of_scope_blocked'] else 'FAIL'}")
    if case.get("zero_dup_llm_verified") is not None:
        parts.append(f"zero_dup:{'OK' if case['zero_dup_llm_verified'] else 'FAIL'}")
    return ", ".join(parts) if parts else "-"


def format_l2_markdown_report(report: dict[str, Any]) -> str:
    """Format an L2 evaluation report dictionary into clean Markdown tables."""
    meta = report.get("metadata") or {}
    s = report.get("summary") or {}
    pure_s = report.get("pure_llm_summary")
    judge_s = report.get("judge_summary")

    is_sim = bool(
        meta.get("simulated")
        or (pure_s and pure_s.get("simulated"))
        or (judge_s and judge_s.get("simulated"))
    )
    mode_label = "Simulated (Mock)" if is_sim else "Live"
    safe_cases_path = _WINDOWS_ABS_PATH_RE.sub(
        "", str(meta.get("cases_path") or "eval/l2_cases.json")
    )

    lines = [
        f"# L2 End-to-End Evaluation Report ({s.get('total_cases', 0)} Cases)",
        "",
        (
            f"> **Run Mode**: `{meta.get('mode', 'mock')}` ({mode_label}) | "
            f"**AMap**: `{meta.get('live_amap_mode', 'auto')}` | "
            f"**Model**: `{meta.get('llm_model', 'mock')}` | "
            f"**Cases**: `{safe_cases_path}` | "
            f"**Generated**: `{meta.get('generated_at', '')}`"
        ),
        "",
        "## Summary Metrics & Gate Targets",
        "",
        "| Metric | Value | Gate Target |",
        "| :--- | :--- | :--- |",
        (
            f"| Total / Passed / Failed | "
            f"{s.get('total_cases', 0)} / {s.get('passed_cases', 0)} / {s.get('failed_cases', 0)} "
            f"| Pass Rate = 100.00% ({_fmt_pct(s.get('pass_rate'))}) |"
        ),
        f"| Cities Covered | {', '.join(s.get('cities_covered') or [])} | >= 6 cities |",
        (
            f"| Itinerary Grounded Rate | {_fmt_pct(s.get('itinerary_grounded_rate'))} "
            "| == 100.00% |"
        ),
        (f"| Recall Grounded Rate | {_fmt_pct(s.get('recall_grounded_rate'))} | Reported |"),
        (
            f"| Feasible Zero-Violation Rate ({s.get('feasible_cases', 0)} cases) | "
            f"{_fmt_pct(s.get('feasible_zero_violation_rate'))} | >= 95.00% |"
        ),
        (
            f"| Edit Intent Fulfillment ({s.get('edit_cases', 0)} cases) | "
            f"{_fmt_pct(s.get('edit_intent_fulfillment_rate'))} | >= 95.00% |"
        ),
        (
            f"| Edit Zero-Regression Rate | {_fmt_pct(s.get('edit_zero_regression_rate'))} "
            "| >= 95.00% |"
        ),
        (
            f"| Edit Frozen-Days Preserved | {_fmt_pct(s.get('edit_frozen_days_preserved_rate'))} "
            "| == 100.00% |"
        ),
        f"| Zero-Dup-LLM Recovery Verified | {_fmt_bool(s.get('zero_dup_llm_verified'))} | True |",
        f"| Restart Lineage Verified | {_fmt_bool(s.get('restart_lineage_verified'))} | True |",
        f"| Out-of-Scope Blocked | {_fmt_bool(s.get('out_of_scope_blocked'))} | True |",
        (
            f"| Latency (Avg / P95 / Max) | "
            f"{s.get('avg_elapsed_ms', 0.0):.2f} / {s.get('p95_elapsed_ms', 0.0):.2f} / "
            f"{s.get('max_elapsed_ms', 0.0):.2f} ms | Reported |"
        ),
        (
            f"| Tokens / Cache Hit / Speedup | "
            f"{s.get('total_tokens', 0)} / {_fmt_pct(s.get('avg_cache_hit_rate'))} / "
            f"{s.get('avg_parallel_speedup', 1.0):.2f}x | Reported |"
        ),
        "",
        "## Per-Case Breakdown",
        "",
        (
            "| ID | City | Category | Mode | HITL | Grounded | Err/Warn | "
            "Edit/Lineage/Block | Time (ms) | Status |"
        ),
        "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- | :---: | :--- |",
    ]

    for case in report.get("cases") or []:
        hitl_seq = "->".join(case.get("interrupt_sequence") or []) or "-"
        hitl_cell = f"{case.get('hitl_steps', 0)} ({hitl_seq})"
        grounded_cell = _fmt_pct(case.get("itinerary_grounded_rate"), digits=0)
        err_warn = (
            f"{case.get('error_violation_count', 0)}/{case.get('warning_violation_count', 0)}"
        )
        special = _format_special_check_cell(case)
        safe_notes = _escape_md_cell("; ".join(str(n) for n in (case.get("notes") or [])))
        status = "PASS" if case.get("passed") else f"FAIL({safe_notes})"
        lines.append(
            f"| {case.get('case_id')} | {case.get('city')} | {case.get('category')} | "
            f"{case.get('mode')} | {hitl_cell} | {grounded_cell} | {err_warn} | "
            f"{special} | {float(case.get('elapsed_ms') or 0.0):.2f} | {status} |"
        )

    if pure_s is not None:
        pure_label = "Simulated (Mock)" if pure_s.get("simulated") else "Live"
        lines.extend(
            [
                "",
                f"## Pure LLM Dual-Metric Comparison ({pure_label})",
                "",
                "| Metric | Value |",
                "| :--- | :--- |",
                f"| Label | {pure_label} |",
                (
                    f"| Compared / OK / Error Cases | "
                    f"{pure_s.get('compared_cases', 0)} / {pure_s.get('ok_cases', 0)} / "
                    f"{pure_s.get('error_cases', 0)} |"
                ),
                (
                    f"| Avg Pure LLM Hallucination Rate | "
                    f"{_fmt_pct(pure_s.get('avg_hallucination_rate'))} |"
                ),
                f"| Avg Pure LLM Grounded Rate | {_fmt_pct(pure_s.get('avg_grounded_rate'))} |",
                (
                    f"| Pure LLM Zero-Violation Rate | "
                    f"{_fmt_pct(pure_s.get('pure_zero_violation_rate'))} |"
                ),
                (
                    f"| Avg Transit/Stop (Pure vs TripAgent) | "
                    f"{pure_s.get('avg_pure_transit_per_stop_min')} vs "
                    f"{pure_s.get('avg_tripagent_transit_per_stop_min')} min |"
                ),
                (
                    f"| Same-Set Transit Saved ({pure_s.get('same_set_cases', 0)} cases) | "
                    f"{pure_s.get('avg_same_set_transit_saved_pct')}% |"
                ),
                (
                    f"| Total Same-Set Error Violations Eliminated | "
                    f"{pure_s.get('total_same_set_violations_eliminated', 0)} |"
                ),
            ]
        )

    if judge_s is not None:
        judge_label = "Simulated (Mock)" if judge_s.get("simulated") else "Live"
        lines.extend(
            [
                "",
                f"## LLM-as-a-Judge Pairwise Evaluation ({judge_label})",
                "",
                "| Metric | Value |",
                "| :--- | :--- |",
                f"| Label | {judge_label} |",
                (
                    f"| Judged / OK Cases | "
                    f"{judge_s.get('judged_cases', 0)} / {judge_s.get('ok_cases', 0)} |"
                ),
                (
                    f"| TripAgent Wins / Pure LLM Wins / Ties | "
                    f"{judge_s.get('tripagent_wins', 0)} / {judge_s.get('pure_llm_wins', 0)} / "
                    f"{judge_s.get('ties', 0)} |"
                ),
                (
                    f"| Avg Overall Score (TripAgent vs Pure LLM) | "
                    f"{judge_s.get('avg_tripagent_overall')} vs "
                    f"{judge_s.get('avg_pure_llm_overall')} |"
                ),
            ]
        )

    return _WINDOWS_ABS_PATH_RE.sub("", "\n".join(lines))


def _parse_case_ids(raw_items: list[str] | None) -> list[str] | None:
    if not raw_items:
        return None
    parsed: list[str] = []
    for item in raw_items:
        for token in item.split(","):
            cleaned = token.strip()
            if cleaned:
                parsed.append(cleaned)
    return parsed or None


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run L2 22-case end-to-end LangGraph + Auto-HITL benchmark suite."
    )
    parser.add_argument(
        "--mode",
        choices=["mock", "live"],
        default="mock",
        help="Execution mode: offline deterministic mock or live API mode (default: mock)",
    )
    parser.add_argument(
        "--cases",
        type=Path,
        default=DEFAULT_L2_CASES_PATH,
        help="Path to L2 cases JSON file (default: eval/l2_cases.json)",
    )
    parser.add_argument(
        "--case-ids",
        nargs="+",
        default=None,
        help="Optional case IDs to run (comma-separated or space-separated)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional max number of cases after filtering",
    )
    parser.add_argument(
        "--live-subset",
        action="store_true",
        help="Filter to cases marked live_eligible=true",
    )
    parser.add_argument(
        "--live-amap-mode",
        choices=["auto", "mcp", "mock"],
        default="auto",
        help="AMap provider mode when --mode live is active (default: auto)",
    )
    parser.add_argument(
        "--live-amap-concurrency",
        type=int,
        default=1,
        help="AMap max concurrency in live mode (default: 1 to avoid QPS throttling)",
    )
    parser.add_argument(
        "--case-delay-seconds",
        type=float,
        default=1.5,
        help="Delay in seconds between live case/baseline stages (default: 1.5)",
    )
    parser.add_argument(
        "--compare-pure-llm",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Run Baseline-1 Pure LLM comparison (default: true in live, false in mock)",
    )
    parser.add_argument(
        "--judge",
        action="store_true",
        help="Run position-debiased pairwise LLM-as-a-Judge evaluation",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional output path for UTF-8 JSON report",
    )
    parser.add_argument(
        "--md-out",
        type=Path,
        default=None,
        help="Optional output path for UTF-8 Markdown report",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if any L2 exit-criteria gate fails",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for L2 benchmark execution, reporting, and gate checks."""
    args = _parse_args(argv)
    try:
        report = asyncio.run(
            run_l2_evaluation(
                cases_path=args.cases,
                mode=args.mode,
                case_ids=_parse_case_ids(args.case_ids),
                limit=args.limit,
                live_subset_only=args.live_subset,
                live_amap_mode=args.live_amap_mode,
                live_amap_concurrency=args.live_amap_concurrency,
                case_delay_seconds=args.case_delay_seconds,
                compare_pure_llm=args.compare_pure_llm,
                enable_judge=args.judge,
            )
        )
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    markdown = format_l2_markdown_report(report)
    print(markdown)

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    if args.md_out is not None:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(markdown, encoding="utf-8")

    if args.strict:
        gate_failures = check_l2_gates(report)
        if gate_failures:
            print("L2 gate failures:", file=sys.stderr)
            for item in gate_failures:
                print(f" - {item}", file=sys.stderr)
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
