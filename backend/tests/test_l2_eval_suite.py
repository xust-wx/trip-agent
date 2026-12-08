from __future__ import annotations

import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_SRC = REPO_ROOT / "backend" / "src"
EVAL_DIR = REPO_ROOT / "eval"
for _path in (BACKEND_SRC, EVAL_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import run_l2_eval
from l2_driver import L2CaseExecution, L2CaseOutcome
from run_l2_eval import (
    DEFAULT_L2_CASES_PATH,
    check_l2_gates,
    format_l2_markdown_report,
    main,
    run_l2_evaluation,
)

from trip_agent.schemas import DayPlan, TripItinerary, TripRequest

_WINDOWS_ABS_PATH_RE = re.compile(r"[a-zA-Z]:\\")


def _snapshot_dir_state(target: Path) -> dict[str, tuple[int, int]] | None:
    if not target.exists():
        return None
    snapshot: dict[str, tuple[int, int]] = {}
    for entry in sorted(target.rglob("*")):
        rel = entry.relative_to(target).as_posix()
        stat = entry.stat()
        snapshot[rel] = (stat.st_size, stat.st_mtime_ns)
    return snapshot


async def test_l2_full_22_case_mock_regression_meets_exit_gates() -> None:
    report = await run_l2_evaluation(
        DEFAULT_L2_CASES_PATH,
        mode="mock",
        compare_pure_llm=False,
        today=dt.date(2026, 12, 8),
    )

    assert check_l2_gates(report) == []

    summary = report["summary"]
    assert summary["total_cases"] == 22
    assert summary["passed_cases"] == 22
    assert summary["failed_cases"] == 0
    assert summary["pass_rate"] == 1.0
    assert summary["itinerary_grounded_rate"] == 1.0
    assert summary["feasible_zero_violation_rate"] >= 0.95
    assert summary["edit_intent_fulfillment_rate"] >= 0.95
    assert summary["edit_zero_regression_rate"] >= 0.95
    assert summary["edit_frozen_days_preserved_rate"] == 1.0
    assert summary["zero_dup_llm_verified"] is True
    assert summary["restart_lineage_verified"] is True
    assert summary["out_of_scope_blocked"] is True
    assert len(summary["cities_covered"]) >= 6

    assert report["pure_llm_summary"] is None
    assert report["judge_summary"] is None
    assert report["metadata"]["mode"] == "mock"
    assert report["metadata"]["simulated"] is True
    assert not _WINDOWS_ABS_PATH_RE.search(report["metadata"]["cases_path"])


async def test_l2_mock_with_simulated_pure_llm_and_judge_labels_simulated() -> None:
    report = await run_l2_evaluation(
        DEFAULT_L2_CASES_PATH,
        mode="mock",
        limit=2,
        compare_pure_llm=True,
        enable_judge=True,
        today=dt.date(2026, 12, 8),
    )

    assert report["summary"]["total_cases"] == 2
    assert report["pure_llm_summary"] is not None
    assert report["pure_llm_summary"]["simulated"] is True
    assert report["pure_llm_summary"]["compared_cases"] == 2
    assert report["judge_summary"] is not None
    assert report["judge_summary"]["simulated"] is True
    assert report["judge_summary"]["judged_cases"] == 2

    for case in report["cases"]:
        assert case["pure_llm"]["simulated"] is True
        assert case["judge"]["simulated"] is True

    markdown = format_l2_markdown_report(report)
    assert "Simulated (Mock)" in markdown
    assert not _WINDOWS_ABS_PATH_RE.search(markdown)


def test_l2_cli_refuses_live_mode_without_llm_api_key(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class _UnconfiguredSettings:
        effective_llm_mode = "mock"
        llm_mode = "mock"
        llm_model = ""
        llm_api_key = ""

    class _FakeLLMClient:
        is_configured = False

    monkeypatch.setattr(run_l2_eval, "Settings", _UnconfiguredSettings)
    monkeypatch.setattr(
        run_l2_eval, "create_llm_client", lambda *_args, **_kwargs: _FakeLLMClient()
    )

    exit_code = main(["--mode", "live", "--limit", "1"])
    captured = capsys.readouterr()

    assert exit_code != 0
    assert "live" in captured.err.lower()


def test_l2_cli_writes_json_and_markdown_reports_without_touching_backend_data(
    tmp_path: Path,
) -> None:
    backend_data_dir = REPO_ROOT / "backend" / "data"
    before_state = _snapshot_dir_state(backend_data_dir)

    json_out = tmp_path / "nested" / "l2_report.json"
    md_out = tmp_path / "nested" / "l2_report.md"

    exit_code = main(
        [
            "--mode",
            "mock",
            "--limit",
            "3",
            "--json-out",
            str(json_out),
            "--md-out",
            str(md_out),
            "--strict",
        ]
    )

    after_state = _snapshot_dir_state(backend_data_dir)
    assert after_state == before_state

    assert exit_code == 0
    assert json_out.exists()
    assert md_out.exists()

    parsed = json.loads(json_out.read_text(encoding="utf-8"))
    md_text = md_out.read_text(encoding="utf-8")

    assert parsed["summary"]["total_cases"] == 3
    assert not _WINDOWS_ABS_PATH_RE.search(json.dumps(parsed["metadata"], ensure_ascii=False))
    assert not _WINDOWS_ABS_PATH_RE.search(md_text)
    assert "L2-01" in md_text
    assert "L2-03" in md_text


def test_l2_gates_and_case_ids_cli_filtering(tmp_path: Path) -> None:
    json_out = tmp_path / "filtered.json"
    exit_code = main(
        [
            "--mode",
            "mock",
            "--case-ids",
            "L2-01,L2-19",
            "--json-out",
            str(json_out),
            "--strict",
        ]
    )
    assert exit_code == 0
    report = json.loads(json_out.read_text(encoding="utf-8"))
    assert [c["case_id"] for c in report["cases"]] == ["L2-01", "L2-19"]
    assert check_l2_gates(report) == []

    failing_report: dict[str, Any] = {
        "summary": {
            "total_cases": 22,
            "pass_rate": 0.95,
            "itinerary_grounded_rate": 0.9,
            "feasible_zero_violation_rate": 0.8,
            "edit_intent_fulfillment_rate": 0.9,
            "edit_zero_regression_rate": 0.9,
            "zero_dup_llm_verified": False,
            "restart_lineage_verified": False,
            "out_of_scope_blocked": False,
        }
    }
    failures = check_l2_gates(failing_report)
    assert len(failures) == 8


def test_summarize_outcomes_counts_feasible_zero_violation_independently_of_passed() -> None:
    feasible_spec: dict[str, Any] = {
        "id": "L2-01",
        "title": "北京经典",
        "city": "北京",
        "category": "entry_a_standard",
        "assertions": {"must_contain_names": ["故宫博物院"]},
    }
    outcome = L2CaseOutcome(
        case_id="L2-01",
        title="北京经典",
        city="北京",
        category="entry_a_standard",
        mode="live",
        live_eligible=True,
        passed=False,
        final_status="completed",
        zero_violation=True,
        error_violation_count=0,
        notes=["missing required POI '故宫博物院'"],
    )

    summary = run_l2_eval._summarize_outcomes([(feasible_spec, outcome)])
    assert summary["feasible_cases"] == 1
    assert summary["pass_rate"] == 0.0
    assert summary["feasible_zero_violation_rate"] == 1.0

    oos_spec: dict[str, Any] = {
        "id": "L2-19",
        "title": "东京越界",
        "city": "东京",
        "category": "unsupported_region",
        "assertions": {"expect_out_of_scope_blocked": True},
    }
    oos_outcome = L2CaseOutcome(
        case_id="L2-19",
        title="东京越界",
        city="东京",
        category="unsupported_region",
        mode="mock",
        passed=True,
        final_status="completed",
        out_of_scope_blocked=True,
    )
    empty_feasible_summary = run_l2_eval._summarize_outcomes([(oos_spec, oos_outcome)])
    assert empty_feasible_summary["feasible_cases"] == 0
    assert empty_feasible_summary["feasible_zero_violation_rate"] is None


def test_summarize_and_markdown_render_none_and_na_for_empty_subset_dimensions(
    tmp_path: Path,
) -> None:
    json_out = tmp_path / "subset.json"
    md_out = tmp_path / "subset.md"
    exit_code = main(
        [
            "--mode",
            "mock",
            "--case-ids",
            "L2-01",
            "--json-out",
            str(json_out),
            "--md-out",
            str(md_out),
            "--strict",
        ]
    )
    assert exit_code == 0

    report = json.loads(json_out.read_text(encoding="utf-8"))
    summary = report["summary"]
    assert summary["edit_cases"] == 0
    assert summary["edit_intent_fulfillment_rate"] is None
    assert summary["edit_zero_regression_rate"] is None
    assert summary["edit_frozen_days_preserved_rate"] is None
    assert summary["zero_dup_llm_verified"] is None
    assert summary["restart_lineage_verified"] is None
    assert summary["out_of_scope_blocked"] is None

    md_text = md_out.read_text(encoding="utf-8")
    assert "| Edit Intent Fulfillment (0 cases) | N/A | >= 95.00% |" in md_text
    assert "| Edit Zero-Regression Rate | N/A | >= 95.00% |" in md_text
    assert "| Edit Frozen-Days Preserved | N/A | == 100.00% |" in md_text
    assert "| Zero-Dup-LLM Recovery Verified | N/A | True |" in md_text
    assert "| Restart Lineage Verified | N/A | True |" in md_text
    assert "| Out-of-Scope Blocked | N/A | True |" in md_text

    full_none_report: dict[str, Any] = {
        "summary": {
            "total_cases": 22,
            "pass_rate": 1.0,
            "itinerary_grounded_rate": 1.0,
            "feasible_zero_violation_rate": None,
            "edit_intent_fulfillment_rate": None,
            "edit_zero_regression_rate": None,
            "zero_dup_llm_verified": None,
            "restart_lineage_verified": None,
            "out_of_scope_blocked": None,
        }
    }
    assert len(check_l2_gates(full_none_report)) == 6


def test_markdown_escapes_pipes_and_whitespace_in_case_notes() -> None:
    report: dict[str, Any] = {
        "metadata": {"mode": "mock", "simulated": True, "cases_path": "eval/l2_cases.json"},
        "summary": {"total_cases": 1, "passed_cases": 0, "failed_cases": 1, "pass_rate": 0.0},
        "cases": [
            {
                "case_id": "L2-01",
                "city": "北京",
                "category": "entry_a_standard",
                "mode": "mock",
                "hitl_steps": 1,
                "interrupt_sequence": ["hitl2"],
                "itinerary_grounded_rate": 1.0,
                "error_violation_count": 0,
                "warning_violation_count": 0,
                "elapsed_ms": 100.0,
                "passed": False,
                "notes": ["line1\n\tline2 | col_break"],
            }
        ],
    }

    md = format_l2_markdown_report(report)
    case_line = next(line for line in md.splitlines() if line.startswith("| L2-01 |"))
    assert "\n" not in case_line
    assert "line1 line2 \\| col_break" in case_line


@pytest.mark.asyncio
async def test_run_optional_baselines_closes_provider_when_cache_init_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed_calls = 0

    class _FakeCache:
        async def initialize(self) -> None:
            raise RuntimeError("cache init boom")

    class _FakeProvider:
        async def aclose(self) -> None:
            nonlocal closed_calls
            closed_calls += 1

    class _FakeMapService:
        def __init__(self, settings: Any) -> None:
            _ = settings
            self.cache = _FakeCache()
            self.provider = _FakeProvider()

    monkeypatch.setattr(run_l2_eval, "MapService", _FakeMapService)
    monkeypatch.setattr(run_l2_eval, "create_llm_client", lambda *_args, **_kwargs: object())

    itinerary = TripItinerary(
        request=TripRequest(destination="北京", days=1, start_date="2026-12-10"),
        days=[DayPlan(day_index=1, stops=[])],
    )
    exec_res = L2CaseExecution(
        outcome=L2CaseOutcome(
            case_id="L2-01",
            title="t",
            city="北京",
            category="entry_a_standard",
            mode="mock",
            passed=True,
            final_status="completed",
        ),
        final_itinerary=itinerary,
    )

    with pytest.raises(RuntimeError, match="cache init boom"):
        await run_l2_eval._run_optional_baselines(
            exec_res,
            mode="mock",
            live_amap_mode="auto",
            do_compare=True,
            enable_judge=False,
            seed=0,
        )
    assert closed_calls == 1


@pytest.mark.asyncio
async def test_live_amap_concurrency_and_case_delay_pacing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    default_args = run_l2_eval._parse_args(["--mode", "live"])
    assert default_args.live_amap_concurrency == 1
    assert default_args.case_delay_seconds == 1.5

    custom_args = run_l2_eval._parse_args(
        ["--mode", "live", "--live-amap-concurrency", "2", "--case-delay-seconds", "0.5"]
    )
    assert custom_args.live_amap_concurrency == 2
    assert custom_args.case_delay_seconds == 0.5

    recorded_concurrency: list[int] = []
    sleep_calls: list[float] = []

    class _FakeSettings:
        effective_llm_mode = "live"
        llm_mode = "live"
        llm_model = "deepseek-chat"
        amap_max_concurrency: int

        def __init__(self, **kwargs: Any) -> None:
            self.amap_max_concurrency = int(kwargs.get("amap_max_concurrency", 5))
            recorded_concurrency.append(self.amap_max_concurrency)

    class _FakeLLMClient:
        is_configured = True

    monkeypatch.setattr(run_l2_eval, "Settings", _FakeSettings)
    monkeypatch.setattr(
        run_l2_eval, "create_llm_client", lambda *_args, **_kwargs: _FakeLLMClient()
    )

    import l2_driver

    monkeypatch.setattr(l2_driver, "Settings", _FakeSettings)
    monkeypatch.setattr(l2_driver, "create_llm_client", lambda *_args, **_kwargs: _FakeLLMClient())

    built = l2_driver._build_case_settings(
        mode="live",
        live_amap_mode="auto",
        cache_db_path=tmp_path / "cache.db",
        live_amap_concurrency=2,
    )
    assert built.amap_max_concurrency == 2

    async def _fake_run_case_safely(
        case_spec: dict[str, Any],
        *,
        mode: str,
        live_amap_mode: str,
        today: dt.date | None,
        live_amap_concurrency: int = 1,
    ) -> L2CaseExecution:
        _ = (mode, live_amap_mode, today)
        recorded_concurrency.append(live_amap_concurrency)
        return L2CaseExecution(
            outcome=L2CaseOutcome(
                case_id=str(case_spec["id"]),
                title=str(case_spec["title"]),
                city=str(case_spec["city"]),
                category=str(case_spec["category"]),
                mode="live",
                passed=True,
                final_status="completed",
            ),
            final_itinerary=TripItinerary(
                request=TripRequest(destination="北京", days=1, start_date="2026-12-10"),
                days=[DayPlan(day_index=1, stops=[])],
            ),
        )

    async def _fake_baselines(*_args: Any, **kwargs: Any) -> tuple[None, None]:
        recorded_concurrency.append(int(kwargs["live_amap_concurrency"]))
        return None, None

    async def _fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)

    monkeypatch.setattr(run_l2_eval, "_run_case_safely", _fake_run_case_safely)
    monkeypatch.setattr(run_l2_eval, "_run_optional_baselines", _fake_baselines)
    monkeypatch.setattr(run_l2_eval.asyncio, "sleep", _fake_sleep)

    await run_l2_evaluation(
        DEFAULT_L2_CASES_PATH,
        mode="live",
        limit=2,
        live_amap_concurrency=3,
        case_delay_seconds=0.25,
        compare_pure_llm=True,
    )

    assert recorded_concurrency.count(3) == 4
    assert sleep_calls == [0.25, 0.25, 0.25]
