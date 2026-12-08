# Phase 5 — L2 End-to-End Multi-Baseline Evaluation & Final Polish Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the L2 end-to-end LangGraph + Auto-HITL evaluation suite (`--mode mock` 22-case zero-cost regression + `--mode live` real DeepSeek vs `Baseline-1 Pure LLM End-to-End` dual-metric comparison + optional `--judge`), generate reproducible JSON/Markdown benchmark reports, and synchronize root `README.md` with measured L2 results.

**Architecture:** Isolate all evaluation code cleanly under `eval/` (`l2_cases.json`, `l2_driver.py`, `l2_baselines.py`, `run_l2_eval.py`) reusing backend `TripSessionRunner`, `MapService`, `optimize_itinerary`, and `evaluate_itinerary` without mutating production runtime behavior; every evaluated case runs inside an isolated `tempfile.TemporaryDirectory()` (`cache.db`, `app.db`, `checkpoints.db`) so `backend/data/` is never touched.

**Tech Stack:** Python >= 3.11, LangGraph (`AsyncSqliteSaver`, `TripSessionRunner`), Pydantic v2, `pytest` / `pytest-asyncio`, `ruff`, DeepSeek OpenAI-compatible `LLMClient` & `MockLLMClient`.

**Spec:** [docs/superpowers/specs/2026-12-03-trip-agent-redesign-design.md](file:///D:/Code/Projects/PyProjects/trip-agent/docs/superpowers/specs/2026-12-03-trip-agent-redesign-design.md) (§5.7, §7.5)

**Explicit Scope Boundary:** SVG coordinate fallback map (P2) was already delivered in Phase 4B; cross-device sync code (P2 optional) is out of scope for Phase 5 unless explicitly requested.

---

## Global Constraints

1. Python >= 3.11; all files under `eval/` and `backend/tests/` MUST pass `.\.venv\Scripts\python.exe -m ruff format --check src tests scripts ..\eval` and `.\.venv\Scripts\python.exe -m ruff check src tests scripts ..\eval` (`line-length = 100`, `E501` enabled).
2. Windows PowerShell 5.1 shell conventions: use `;` and check `$LASTEXITCODE`, never `&&` or `||`.
3. Zero external network calls or API keys required during `pytest` (`addopts = "-m 'not live'"`) and `--mode mock`; `--mode live` must verify `Settings().effective_llm_mode == "live"` upfront and refuse to silently fall back to `MockLLMClient` while claiming live metrics.
4. Every L2 case must use an isolated temporary directory for SQLite (`cache.db`, `app.db`, `checkpoints.db`) and isolated `user_id`, properly closing checkpointer context and `runner.map_service.provider.aclose()` (if present) so `backend/data/` is never modified.
5. Honest reporting: in `--mode mock`, any `Pure LLM` or `Judge` simulation must be explicitly flagged `simulated: true` in JSON and labeled `Simulated (Mock)` in Markdown so it can never be mistaken for real DeepSeek metrics.
6. Import bootstrap consistency: each module in `eval/` inserts `REPO_ROOT / "backend" / "src"` and `REPO_ROOT / "eval"` into `sys.path` if absent before importing `trip_agent.*` or sibling `l2_*` modules.

## Review Focus

1. **HITL Driver Infinite Loop / Unexpected Interrupt**: If `resume_hitl` keeps returning `waiting_hitl` past `max_hitl_steps` (default `6`) or exhausts scripted responses while still interrupted, `run_l2_case` MUST abort cleanly with `passed=False` and an explicit error note rather than looping forever (pinned in Task 1 `backend/tests/test_l2_driver.py`).
2. **Pure LLM 100% Hallucination / Zero Grounded Stops (Divide-by-Zero Guard)**: When `Pure LLM` produces 0 grounded stops (or 0 total stops / 0 core transit), `hallucination_rate`, `avg_transit_per_stop_min`, and `same_set_transit_saved_pct` MUST handle zero denominators cleanly (`None` where undefined, `1.0` for 0 grounded out of >0 stops) without raising `ZeroDivisionError` or crashing `optimize_itinerary` (pinned in Task 2 `backend/tests/test_l2_baselines.py`).
3. **Dynamic Relative Date Resolution**: `l2_cases.json` MUST use dynamic placeholders (`{{next_monday}}`, `{{today+3}}`, `{{today+4}}`, `{{today+20}}`, etc.) resolved against `shanghai_today()` at runtime so Monday museum closures and 16-day forecast vs climate-only windows never drift into past dates (pinned in Task 1 `backend/tests/test_l2_driver.py`).
4. **`--mode live` Missing Key Refusal & Per-Case Failure Resilience**: `--mode live` MUST fail fast with non-zero exit code when `effective_llm_mode != "live"`; during a live multi-case run, if one case's Pure LLM or Judge call raises an exception, the runner records the case-level error cleanly and finishes the remaining cases + report without aborting the entire run (pinned in Task 2 & Task 3 tests).
5. **Strict SQLite / Workspace Isolation & Cleanup**: Running `run_l2_evaluation` MUST NOT create or modify any files under `backend/data/` and MUST NOT leak `UserPreferences` between cases (pinned in Task 1 & Task 3 tests).

---

## File Structure

| File | Action | Responsibility |
| :--- | :--- | :--- |
| `eval/l2_cases.json` | Create | 22-case L2 golden benchmark suite (6 cities, Entry A/B, HITL confirm/revise, custom POI invalid/valid, partial replans, `restart_trip`, foreign intercept, closures, rain, return hub, budget; 5 `live_eligible: true` cases) |
| `eval/l2_driver.py` | Create | Placeholder date resolver, `AutoHITLDriver`, `L2CaseOutcome` / `L2CaseExecution`, isolated `run_l2_case(...)` |
| `eval/l2_baselines.py` | Create | `Baseline-1 (Pure LLM End-to-End)` dual-metric comparator (`run_pure_llm_comparison`) + optional `LLM-as-a-Judge` (`evaluate_with_judge`) |
| `eval/run_l2_eval.py` | Create | L2 CLI runner (`--mode mock\|live`, filtering, gate checks, JSON/Markdown report formatting) |
| `backend/tests/test_l2_driver.py` | Create | Task 1 unit tests (placeholders, loop cap, custom POI zero-dup-LLM, partial edit freeze, restart lineage, foreign block, isolation) |
| `backend/tests/test_l2_baselines.py` | Create | Task 2 unit tests (dual-metric math, 0-grounded safety, LLM error resilience, pairwise judge order unmapping) |
| `backend/tests/test_l2_eval_suite.py` | Create | Task 3 unit tests (22-case mock regression gates, simulated pure-llm + judge pipeline, missing live key refusal, JSON/MD outputs, isolation) |
| `eval/reports/l2_mock_report.json` | Create | Reproducible 22-case L2 Mock evaluation JSON artifact |
| `eval/reports/l2_mock_report.md` | Create | Reproducible 22-case L2 Mock evaluation Markdown report |
| `eval/reports/l2_live_report.json` | Create (conditional) | Live DeepSeek vs Pure LLM comparison JSON artifact (only when local `effective_llm_mode == "live"`) |
| `eval/reports/l2_live_report.md` | Create (conditional) | Live DeepSeek vs Pure LLM comparison Markdown report (only when local `effective_llm_mode == "live"`) |
| `README.md` | Modify | Synchronize L2 evaluation summary table, CLI commands, report links, and mark Phase 5 completed in roadmap |

---

### Task 1: L2 22-Case Benchmark Spec & Auto-HITL Driver (`eval/l2_cases.json`, `eval/l2_driver.py`)

**Files:**
- Create: `eval/l2_cases.json`
- Create: `eval/l2_driver.py`
- Test: `backend/tests/test_l2_driver.py`

**Interfaces:**
- Consumes: `Settings`, `TripSessionRunner`, `AppDatabase`, `AGENT_STATE_MODELS`, `open_sqlite_checkpointer`, `evaluate_itinerary`, `shanghai_today`, `TripItinerary`, `WeatherDay`, `SessionRunResult`
- Produces:
  - `resolve_case_placeholders(case_spec: dict[str, Any], today: dt.date | None = None) -> dict[str, Any]`
  - `class L2CaseOutcome(BaseModel)` with fields: `case_id: str`, `title: str`, `city: str`, `category: str`, `mode: Literal["mock", "live"]`, `live_eligible: bool`, `passed: bool`, `final_status: str`, `interrupt_sequence: list[str]`, `hitl_steps: int`, `itinerary_grounded_rate: float | None`, `recall_grounded_rate: float | None`, `error_violation_count: int`, `warning_violation_count: int`, `error_violation_codes: list[str]`, `zero_violation: bool | None`, `repair_rounds: int`, `total_transit_min: int | None`, `avg_transit_per_stop_min: float | None`, `edit_intent_fulfilled: bool | None`, `edit_zero_regression: bool | None`, `edit_frozen_days_preserved: bool | None`, `zero_dup_llm_verified: bool | None`, `restart_lineage_verified: bool | None`, `out_of_scope_blocked: bool | None`, `elapsed_ms: float`, `total_tokens: int`, `llm_calls: int`, `cache_hit_rate: float`, `parallel_speedup: float`, `data_sources: dict[str, Any]`, `notes: list[str]`
  - `class L2CaseExecution(BaseModel)` (with `model_config = ConfigDict(arbitrary_types_allowed=True)`): `outcome: L2CaseOutcome`, `final_itinerary: TripItinerary | None = None`, `weather_days: list[WeatherDay] = Field(default_factory=list)`, `final_response_text: str = ""`
  - `class AutoHITLDriver`: consumes scripted `hitl1` / `hitl2` queues (with safe default fallback actions when no explicit override script is supplied) and generates structured `resume_payload` dicts from live `interrupt_payload` options.
  - `async def run_l2_case(case_spec: dict[str, Any], *, mode: Literal["mock", "live"] = "mock", live_amap_mode: Literal["auto", "mcp", "mock"] = "auto", max_hitl_steps: int = 6, today: dt.date | None = None) -> L2CaseExecution`

- [ ] **Step 1: Write failing tests in `backend/tests/test_l2_driver.py`**

Create `backend/tests/test_l2_driver.py` covering:
- `test_resolve_case_placeholders_supports_relative_dates_without_mutation()`: asserts `{{today+3}}`, `{{today+20}}`, `{{next_monday}}`, and `{{next_tuesday}}` resolve deterministically for a pinned `today=dt.date(2026, 12, 8)` without mutating input.
- `test_l2_cases_catalog_covers_22_cases_six_cities_and_key_categories()`: asserts `eval/l2_cases.json` has `>= 22` cases covering all 6 mock cities (`北京`, `杭州`, `成都`, `西安`, `厦门`, `上海`), `>= 5` partial-replan cases, `>= 2` `restart_trip` cases, `>= 2` foreign/out-of-scope cases, `>= 1` custom-POI recovery case, and `>= 5` `live_eligible: true` cases.
- `test_run_l2_case_aborts_cleanly_on_max_hitl_steps_exhaustion()`: monkeypatches `TripSessionRunner.resume_hitl` (or supplies a case whose HITL script is forced into infinite `waiting_hitl`) and asserts `run_l2_case(..., max_hitl_steps=2)` terminates cleanly with `outcome.passed is False` and `"max_hitl_steps"` (or explicit loop cap note) in `outcome.notes`.
- `test_run_l2_case_executes_key_scenarios_and_preserves_backend_data_isolation()`: runs selected real mock cases from `eval/l2_cases.json` (custom POI zero-dup-LLM recovery, Entry B partial replan with frozen Day 1 check, `restart_trip` child lineage, and foreign city block), asserts expected boolean verification flags (`zero_dup_llm_verified`, `edit_frozen_days_preserved`, `restart_lineage_verified`, `out_of_scope_blocked`), and verifies `backend/data/` files are untouched.

- [ ] **Step 2: Run failing tests**

Run (from `backend/`):
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_l2_driver.py -v
```
Expected: FAIL with `ModuleNotFoundError` / `FileNotFoundError` (`eval/l2_cases.json` & `eval/l2_driver.py` do not exist yet).

- [ ] **Step 3: Author `eval/l2_cases.json` (22 golden end-to-end cases)**

Include 22 realistic multi-turn LangGraph cases using relative date placeholders (`{{today+3}}`, `{{next_monday}}`, `{{today+20}}`, etc.):
- **Entry A standard / constraints (6 cases)**: Beijing 4d classic (`live_eligible`), Hangzhou 2d Entry A with custom POI invalid->valid recovery (`live_eligible`), Chengdu 3d balanced (`live_eligible`), Xi'an 3d cultural (`live_eligible`), Xiamen 3d relaxed (`live_eligible`), Shanghai 2d intensive.
- **Entry B recommendation & climate/weather edge cases (3 cases)**: vague warm/food recommendation -> HITL #1 confirm Hangzhou; Beijing Monday museum closure check; far-future `{{today+20}}` low weather confidence check; budget constraint check / return hub check. (Ensure total reaches exactly 22 with clear non-overlapping IDs `L2-01`..`L2-22`).
- **HITL #1 / #2 Revise & Follow-up turns (5 partial-replan cases)**: Day 2 relaxed / pace tweak (assert Day 1 frozen), remove POI / swap attraction, add POI, replace hotel (assert attraction order preserved), avoid-crowd / indoor rainy day follow-up.
- **Restart Lineage (`restart_trip`) (2 cases)**: Hangzhou -> switch to Chengdu 3d; Beijing -> switch to Xi'an 2d (assert `parent_thread_id == parent.thread_id` and original trip intact).
- **Guardrails & Out-of-Scope (2 cases)**: Tokyo 3d foreign destination block; Bangkok 4d foreign destination block.

- [ ] **Step 4: Implement `eval/l2_driver.py`**

Implement:
- Consistent `REPO_ROOT / "backend" / "src"` & `REPO_ROOT / "eval"` `sys.path` bootstrap.
- `resolve_case_placeholders(case_spec, today=None)` handling `{{today}}`, `{{today+N}}`, `{{next_monday}}`, `{{next_tuesday}}`, `{{next_friday}}`.
- `AutoHITLDriver` supporting per-stage script lists (`hitl1_scripts`, `hitl2_scripts`), selecting candidate POIs/hotels cleanly when scripts omit explicit IDs, and refusing to silently loop forever (`max_hitl_steps`).
- `run_l2_case(...)`: creates isolated `tempfile.TemporaryDirectory(prefix="trip_l2_")` for `cache.db`, `app.db`, `checkpoints.db`; configures `Settings` according to `mode` (`mock` sets all 4 modes to `"mock"`; `live` checks `Settings().effective_llm_mode == "live"` and respects `live_amap_mode`); runs `start_or_chat` -> HITL loop -> optional `follow_up_turns` (for partial edits or `restart_trip`); closes `runner.map_service.provider.aclose()` if callable; verifies all case assertions (`min_days`, `must_contain_names`, `day_exclude_names`, `verify_zero_dup_llm`, `verify_frozen_untouched_days`, `verify_restart_lineage`, `expect_out_of_scope_blocked`, `max_error_violations`) and populates `L2CaseExecution`.

- [ ] **Step 5: Run tests & ruff checks**

Run (from `backend/`):
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_l2_driver.py -v; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
.\.venv\Scripts\python.exe -m ruff format --check tests/test_l2_driver.py ..\eval\l2_driver.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
.\.venv\Scripts\python.exe -m ruff check tests/test_l2_driver.py ..\eval\l2_driver.py
```
Expected: All tests PASS and ruff exits 0.

- [ ] **Step 6: Commit Task 1**

```powershell
git add eval/l2_cases.json eval/l2_driver.py backend/tests/test_l2_driver.py
git commit -m "feat(eval): add L2 22-case suite and isolated AutoHITLDriver"
```

---

### Task 2: Baseline-1 (`Pure LLM End-to-End`) Dual-Metric Comparator & Optional `LLM-as-a-Judge` (`eval/l2_baselines.py`)

**Files:**
- Create: `eval/l2_baselines.py`
- Test: `backend/tests/test_l2_baselines.py`

**Interfaces:**
- Consumes: `LLMClientProtocol`, `MapService`, `POICandidate`, `GroundedPOI`, `DayPlan`, `ScheduledStop`, `TransitLeg`, `TripItinerary`, `TripRequest`, `WeatherDay`, `evaluate_itinerary`, `optimize_itinerary`, `TravelMatrixResult`
- Produces:
  - `PureLLMRawStop`, `PureLLMRawDay`, `PureLLMRawItinerary`
  - `PureLLMComparisonResult`
  - `JudgeScore`, `PairwiseJudgeResult`
  - `async def run_pure_llm_comparison(request: TripRequest, tripagent_itinerary: TripItinerary, *, llm_client: LLMClientProtocol, map_service: MapService, weather: list[WeatherDay], simulated: bool = False) -> PureLLMComparisonResult`
  - `async def evaluate_with_judge(request: TripRequest, tripagent_itinerary: TripItinerary, pure_llm_summary: str, *, llm_client: LLMClientProtocol, simulated: bool = False, seed: int = 0) -> PairwiseJudgeResult`

- [ ] **Step 1: Write failing tests in `backend/tests/test_l2_baselines.py`**

Create `backend/tests/test_l2_baselines.py` covering:
- `test_pure_llm_comparison_computes_dual_metrics_on_mixed_real_and_hallucinated_stops()`: uses a stub `LLMClientProtocol` returning a 1-day `PureLLMRawItinerary` containing 2 real mock Beijing POIs + 1 nonexistent hallucinated POI (`"不存在的水晶宫"`), verifies:
  - `status == "ok"`, `raw_stop_count == 3`, `grounded_stop_count == 2`, `hallucinated_stops == ["不存在的水晶宫"]`, `hallucination_rate == pytest.approx(1 / 3, abs=1e-4)`
  - Metric #1 (`pure_avg_transit_per_stop_min`, `pure_error_violations`) and Metric #2 (`same_set_poi_count == 2`, `same_set_pure_core_transit_min`, `same_set_reopt_core_transit_min`, `same_set_transit_saved_pct`) are both populated accurately.
- `test_pure_llm_comparison_handles_all_hallucinated_zero_grounded_without_div_zero()`: stub returns only nonexistent POIs (`grounded_stop_count == 0`); verifies `status == "ok"`, `hallucination_rate == 1.0`, `pure_avg_transit_per_stop_min is None`, `same_set_transit_saved_pct is None`, and no `ZeroDivisionError` occurs.
- `test_pure_llm_comparison_catches_llm_failure_gracefully()`: stub raises `RuntimeError("timeout")`; verifies `status == "error"` and `"timeout" in result.error`.
- `test_evaluate_with_judge_unmaps_randomized_ab_order()`: checks both `simulated=True` deterministic scoring and a stubbed LLM judge where TripAgent is randomly placed in slot A vs slot B (`seed=0` vs `seed=1`), verifying `winner` always maps back accurately to `"tripagent"` vs `"pure_llm"`.

- [ ] **Step 2: Run failing tests**

Run (from `backend/`):
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_l2_baselines.py -v
```
Expected: FAIL with `ModuleNotFoundError` (`eval/l2_baselines.py` missing).

- [ ] **Step 3: Implement `eval/l2_baselines.py`**

Implement cleanly:
- Single structured LLM call (`complete_structured(..., PureLLMRawItinerary)`) prompting the model to act as an unconstrained end-to-end planner producing `hotel_name` + daily stops with `name`, `category`, `start_time`, `duration_min`.
- Anchor each unique stop via `map_service.ground_candidate(...)` (excluding bogus `"不存在"` / low-confidence ungrounded names); parse time windows safely (`HH:MM` clamped to `0..1439`), compute grounded legs via `map_service.build_travel_matrix_detailed(...)` to build `pure_days`, audit via `evaluate_itinerary(request, pure_days, weather, hotel_anchor=pure_hotel)` for Metric #1 (`hallucination_rate`, `pure_error_violations`, `pure_avg_transit_per_stop_min`).
- Feed the exact same `grounded_attractions` set (and grounded `pure_hotel`) into `optimize_itinerary(request, grounded_attractions, map_service, weather=weather, selected_hotel=pure_hotel)` for Metric #2 (same-set fair comparison: `same_set_pure_core_transit_min` vs `same_set_reopt_core_transit_min`, `same_set_transit_saved_pct`, `same_set_violations_eliminated`). Guard every denominator (`> 0`) so 0 grounded stops or 0 transit never divides by zero.
- Implement `evaluate_with_judge`: when `simulated=True`, derive deterministic transparent rubric scores from groundedness and violations (`simulated=True`); when `simulated=False`, randomize Candidate A / Candidate B order via `seed % 2 == 0`, call `llm_client.complete_structured(..., _RawPairwiseJudge)` to prevent position bias, and unmap back to `tripagent` vs `pure_llm`. Catch exceptions cleanly into `status="error"`.

- [ ] **Step 4: Run tests & ruff checks**

Run (from `backend/`):
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_l2_baselines.py -v; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
.\.venv\Scripts\python.exe -m ruff format --check tests/test_l2_baselines.py ..\eval\l2_baselines.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
.\.venv\Scripts\python.exe -m ruff check tests/test_l2_baselines.py ..\eval\l2_baselines.py
```
Expected: All tests PASS and ruff exits 0.

- [ ] **Step 5: Commit Task 2**

```powershell
git add eval/l2_baselines.py backend/tests/test_l2_baselines.py
git commit -m "feat(eval): add Baseline-1 Pure LLM dual-metric comparator and pairwise judge"
```

---

### Task 3: L2 Benchmark Runner CLI & Exit-Criteria Gate Suite (`eval/run_l2_eval.py`, `backend/tests/test_l2_eval_suite.py`)

**Files:**
- Create: `eval/run_l2_eval.py`
- Test: `backend/tests/test_l2_eval_suite.py`

**Interfaces:**
- Consumes: `run_l2_case`, `L2CaseOutcome`, `resolve_case_placeholders` (`eval/l2_driver.py`), `run_pure_llm_comparison`, `evaluate_with_judge`, `PureLLMComparisonResult`, `PairwiseJudgeResult` (`eval/l2_baselines.py`), `Settings`, `MapService`, `create_llm_client`
- Produces:
  - `async def run_l2_evaluation(cases_path: Path = DEFAULT_L2_CASES_PATH, *, mode: Literal["mock", "live"] = "mock", case_ids: list[str] | None = None, limit: int | None = None, live_subset_only: bool = False, live_amap_mode: Literal["auto", "mcp", "mock"] = "auto", compare_pure_llm: bool | None = None, enable_judge: bool = False, today: dt.date | None = None) -> dict[str, Any]`
  - `def check_l2_gates(report: dict[str, Any]) -> list[str]`
  - `def format_l2_markdown_report(report: dict[str, Any]) -> str`
  - `def main(argv: list[str] | None = None) -> int`

- [ ] **Step 1: Write failing tests in `backend/tests/test_l2_eval_suite.py`**

Create `backend/tests/test_l2_eval_suite.py` covering:
- `test_l2_full_22_case_mock_regression_meets_exit_gates()`: runs `run_l2_evaluation(..., mode="mock", compare_pure_llm=False)`, asserts `check_l2_gates(report) == []`, `summary["total_cases"] == 22`, `summary["pass_rate"] == 1.0`, `summary["itinerary_grounded_rate"] == 1.0`, `summary["feasible_zero_violation_rate"] >= 0.95`, `summary["edit_intent_fulfillment_rate"] >= 0.95`, `summary["edit_zero_regression_rate"] >= 0.95`, `summary["zero_dup_llm_verified"] is True`, `summary["restart_lineage_verified"] is True`, and `summary["out_of_scope_blocked"] is True`.
- `test_l2_mock_with_simulated_pure_llm_and_judge_labels_simulated()`: runs `run_l2_evaluation(..., mode="mock", limit=2, compare_pure_llm=True, enable_judge=True)`, verifies JSON `pure_llm_summary["simulated"] is True` and `format_l2_markdown_report(report)` explicitly contains `"Simulated (Mock)"`.
- `test_l2_cli_refuses_live_mode_without_llm_api_key(monkeypatch, tmp_path)`: monkeypatches `Settings` (or clears `LLM_API_KEY` env / sets `LLM_MODE=mock`) and asserts `main(["--mode", "live", "--limit", "1"])` exits non-zero (`!= 0`) without crashing with an unhandled traceback.
- `test_l2_cli_writes_json_and_markdown_reports_without_touching_backend_data(tmp_path)`: runs `main(["--mode", "mock", "--limit", "3", "--json-out", ..., "--md-out", ...])`, verifies both files exist, JSON parses cleanly, Markdown renders tables, and `backend/data/` was not created or modified.

- [ ] **Step 2: Run failing tests**

Run (from `backend/`):
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_l2_eval_suite.py -v
```
Expected: FAIL with `ModuleNotFoundError` (`eval/run_l2_eval.py` missing).

- [ ] **Step 3: Implement `eval/run_l2_eval.py`**

Implement:
- Upfront `mode == "live"` validation checking `Settings().effective_llm_mode == "live"` (if not, emit clear message & exit code `2` cleanly in `main()`, or raise `RuntimeError` in `run_l2_evaluation`).
- Case loading & filtering (`case_ids`, `live_subset_only`, `limit`), running each case in isolated temp resources, handling per-case exceptions cleanly (recording failure note instead of aborting batch), and running `run_pure_llm_comparison` / `evaluate_with_judge` when enabled on cases with a `final_itinerary` (using temporary `MapService` whose `provider.aclose()` is awaited in `finally`).
- Aggregate `summary`: pass rate, cities covered, grounded rates, feasible zero-violation rate, edit fulfillment & zero-regression rates, HITL zero-dup-LLM / restart lineage / foreign block gates, cache hit rate, P95 latency, plus `pure_llm_summary` (avg hallucination rate, Pure LLM violation rate, per-stop transit comparison, same-set transit saved %, violations eliminated, `simulated: bool`) and `judge_summary` when enabled.
- Implement `check_l2_gates(report)` and clean Markdown formatting (`format_l2_markdown_report`) clearly marking simulated vs live runs, environment modes, per-case breakdown, and Pure LLM dual-metric comparison table.

- [ ] **Step 4: Run tests & ruff checks**

Run (from `backend/`):
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_l2_eval_suite.py -v; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
.\.venv\Scripts\python.exe -m ruff format --check tests/test_l2_eval_suite.py ..\eval\run_l2_eval.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
.\.venv\Scripts\python.exe -m ruff check tests/test_l2_eval_suite.py ..\eval\run_l2_eval.py
```
Expected: All tests PASS and ruff exits 0.

- [ ] **Step 5: Commit Task 3**

```powershell
git add eval/run_l2_eval.py backend/tests/test_l2_eval_suite.py
git commit -m "feat(eval): add L2 CLI runner, Markdown/JSON reporter, and gate tests"
```

---

### Task 4: Generate L2 Reports, Synchronize Root `README.md`, and Run Full Verification Gates

**Files:**
- Create: `eval/reports/l2_mock_report.json`
- Create: `eval/reports/l2_mock_report.md`
- Create (conditional, if `effective_llm_mode == "live"`): `eval/reports/l2_live_report.json`, `eval/reports/l2_live_report.md`
- Modify: `README.md`

**Interfaces:**
- Consumes: `eval/run_l2_eval.py`, `eval/run_l1_eval.py`, `backend/pyproject.toml`, `frontend/package.json`
- Produces: Reproducible L2 evaluation artifacts and up-to-date root documentation

- [ ] **Step 1: Generate L2 22-case Mock Report**

Run (from `backend/`):
```powershell
.\.venv\Scripts\python.exe ..\eval\run_l2_eval.py --mode mock --json-out ..\eval\reports\l2_mock_report.json --md-out ..\eval\reports\l2_mock_report.md --strict
```
Expected: Exit code `0`, both report files written under `eval/reports/`.

- [ ] **Step 2: Run Live DeepSeek L2 Comparison Report (when configured)**

Check whether real DeepSeek credentials are active:
```powershell
Push-Location backend; .\.venv\Scripts\python.exe -c "from trip_agent.core import Settings; s = Settings(); print(s.effective_llm_mode, s.effective_amap_mode, s.llm_model)"; Pop-Location
```
If `effective_llm_mode == "live"`, execute the representative `live_eligible` subset comparison (`--live-subset --compare-pure-llm --judge`):
```powershell
Push-Location backend; .\.venv\Scripts\python.exe ..\eval\run_l2_eval.py --mode live --live-subset --compare-pure-llm --judge --json-out ..\eval\reports\l2_live_report.json --md-out ..\eval\reports\l2_live_report.md; Pop-Location
```
Record exact observed modes, case count, and dual-metric numbers without modifying or fabricating any metric. If external LLM fails/is unavailable, document exact observed output and stop/report cleanly.

- [ ] **Step 3: Synchronize Root `README.md`**

Update `README.md`:
- Add **L2 端到端自动 HITL 评测（含多基线对比）** subsection right after L1 results with exact reproduction commands (`--mode mock` and `--mode live --live-subset --compare-pure-llm --judge`), links to `eval/l2_cases.json`, `eval/run_l2_eval.py`, and `eval/reports/...`, and exact observed tables (`L2 Mock 22 Cases` + `L2 Live vs Pure LLM Dual-Metric` if generated).
- Update `目录结构` (`eval/` tree listing `l2_cases.json`, `l2_driver.py`, `l2_baselines.py`, `run_l2_eval.py`, `reports/`) and `交付路线图与当前状态` table marking **Phase 5 — L2 评测与文档收尾** as `已完成`.
- Ensure zero machine-specific absolute paths (`Select-String -Pattern '[a-zA-Z]:\\'` returns zero matches).

- [ ] **Step 4: Run Full Cross-Repo Verification Gates**

Run (PowerShell 5.1):
```powershell
Push-Location backend
.\.venv\Scripts\python.exe -m ruff format --check src tests scripts ..\eval; if ($LASTEXITCODE -ne 0) { Pop-Location; exit $LASTEXITCODE }
.\.venv\Scripts\python.exe -m ruff check src tests scripts ..\eval; if ($LASTEXITCODE -ne 0) { Pop-Location; exit $LASTEXITCODE }
.\.venv\Scripts\python.exe -m pytest -q; $p = $LASTEXITCODE
Pop-Location
if ($p -ne 0) { exit $p }
Push-Location frontend
npm test; if ($LASTEXITCODE -ne 0) { Pop-Location; exit $LASTEXITCODE }
npm run build; if ($LASTEXITCODE -ne 0) { Pop-Location; exit $LASTEXITCODE }
Pop-Location
Write-Output "ALL_GATES_PASSED"
```
Expected: `ruff` clean, all `pytest` suites green (including new L2 test suites), `frontend` `npm test` (46 passed) & `npm run build` (0 errors) green.

- [ ] **Step 5: Commit Task 4**

```powershell
git add README.md eval/reports/
git commit -m "docs(eval): add Phase 5 L2 evaluation reports and finalize README"
```
