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
from run_l2_eval import (
    DEFAULT_L2_CASES_PATH,
    check_l2_gates,
    format_l2_markdown_report,
    main,
    run_l2_evaluation,
)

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
