# L2 End-to-End Evaluation Report (5 Cases)

> **Run Mode**: `live` (Live) | **AMap**: `auto` | **Model**: `deepseek-chat` | **Cases**: `eval/l2_cases.json` | **Generated**: `2026-12-08T03:08:24+00:00`

## Summary Metrics & Gate Targets

| Metric | Value | Gate Target |
| :--- | :--- | :--- |
| Total / Passed / Failed | 5 / 1 / 4 | Pass Rate = 100.00% (20.00%) |
| Cities Covered | 北京, 厦门, 成都, 杭州, 西安 | >= 6 cities |
| Itinerary Grounded Rate | 100.00% | == 100.00% |
| Recall Grounded Rate | 35.28% | Reported |
| Feasible Zero-Violation Rate (5 cases) | 20.00% | >= 95.00% |
| Edit Intent Fulfillment (0 cases) | 100.00% | >= 95.00% |
| Edit Zero-Regression Rate | 100.00% | >= 95.00% |
| Edit Frozen-Days Preserved | 100.00% | == 100.00% |
| Zero-Dup-LLM Recovery Verified | True | True |
| Restart Lineage Verified | False | True |
| Out-of-Scope Blocked | False | True |
| Latency (Avg / P95 / Max) | 29587.85 / 34439.12 / 35181.17 ms | Reported |
| Tokens / Cache Hit / Speedup | 23332 / 9.20% / 2.11x | Reported |

## Per-Case Breakdown

| ID | City | Category | Mode | HITL | Grounded | Err/Warn | Edit/Lineage/Block | Time (ms) | Status |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- | :---: | :--- |
| L2-01 | 北京 | entry_a_standard | live | 1 (hitl2) | 100% | 0/0 | - | 31470.94 | FAIL(missing required POI '故宫博物院') |
| L2-02 | 杭州 | entry_a_custom_poi | live | 2 (hitl2->hitl2) | 100% | 0/1 | zero_dup:OK | 31091.77 | FAIL(missing required POI '灵隐寺') |
| L2-03 | 成都 | entry_a_standard | live | 1 (hitl2) | 100% | 0/0 | - | 35181.17 | FAIL(missing required POI '成都大熊猫繁育研究基地') |
| L2-04 | 西安 | entry_a_standard | live | 1 (hitl2) | 100% | 2/1 | - | 24961.69 | FAIL(missing required POI '秦始皇帝陵博物院(兵马俑)'; error_violations=['MUST_VISIT_MISSING', 'MUST_VISIT_MISSING'] exceeds max=0) |
| L2-05 | 厦门 | entry_a_standard | live | 1 (hitl2) | 100% | 0/2 | - | 25233.67 | PASS |

## Pure LLM Dual-Metric Comparison (Live)

| Metric | Value |
| :--- | :--- |
| Label | Live |
| Compared / OK / Error Cases | 5 / 4 / 1 |
| Avg Pure LLM Hallucination Rate | 23.44% |
| Avg Pure LLM Grounded Rate | 76.55% |
| Pure LLM Zero-Violation Rate | 25.00% |
| Avg Transit/Stop (Pure vs TripAgent) | 49.2 vs 72.31 min |
| Same-Set Transit Saved (4 cases) | 15.26% |
| Total Same-Set Error Violations Eliminated | 24 |

## LLM-as-a-Judge Pairwise Evaluation (Live)

| Metric | Value |
| :--- | :--- |
| Label | Live |
| Judged / OK Cases | 5 / 5 |
| TripAgent Wins / Pure LLM Wins / Ties | 4 / 1 / 0 |
| Avg Overall Score (TripAgent vs Pure LLM) | 3.35 vs 2.35 |