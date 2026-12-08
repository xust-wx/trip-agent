# L2 End-to-End Evaluation Report (5 Cases)

> **Run Mode**: `live` (Live) | **AMap**: `auto` | **Model**: `deepseek-chat` | **Cases**: `eval/l2_cases.json` | **Generated**: `2026-12-08T03:29:32+00:00`

## Summary Metrics & Gate Targets

| Metric | Value | Gate Target |
| :--- | :--- | :--- |
| Total / Passed / Failed | 5 / 1 / 4 | Pass Rate = 100.00% (20.00%) |
| Cities Covered | 北京, 厦门, 成都, 杭州, 西安 | >= 6 cities |
| Itinerary Grounded Rate | 100.00% | == 100.00% |
| Recall Grounded Rate | 78.28% | Reported |
| Feasible Zero-Violation Rate (5 cases) | 80.00% | >= 95.00% |
| Edit Intent Fulfillment (0 cases) | N/A | >= 95.00% |
| Edit Zero-Regression Rate | N/A | >= 95.00% |
| Edit Frozen-Days Preserved | N/A | == 100.00% |
| Zero-Dup-LLM Recovery Verified | True | True |
| Restart Lineage Verified | N/A | True |
| Out-of-Scope Blocked | N/A | True |
| Latency (Avg / P95 / Max) | 40559.23 / 48615.85 / 50061.73 ms | Reported |
| Tokens / Cache Hit / Speedup | 23944 / 3.73% / 2.18x | Reported |

## Per-Case Breakdown

| ID | City | Category | Mode | HITL | Grounded | Err/Warn | Edit/Lineage/Block | Time (ms) | Status |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- | :---: | :--- |
| L2-01 | 北京 | entry_a_standard | live | 1 (hitl2) | 100% | 0/0 | - | 39855.22 | PASS |
| L2-02 | 杭州 | entry_a_custom_poi | live | 2 (hitl2->hitl2) | 100% | 0/0 | zero_dup:OK | 31077.83 | FAIL(missing required POI '灵隐寺') |
| L2-03 | 成都 | entry_a_standard | live | 1 (hitl2) | 100% | 0/0 | - | 42832.32 | FAIL(missing required POI '成都大熊猫繁育研究基地') |
| L2-04 | 西安 | entry_a_standard | live | 1 (hitl2) | 100% | 2/0 | - | 50061.73 | FAIL(missing required POI '秦始皇帝陵博物院(兵马俑)'; error_violations=['MUST_VISIT_MISSING', 'MUST_VISIT_MISSING'] exceeds max=0) |
| L2-05 | 厦门 | entry_a_standard | live | 1 (hitl2) | 100% | 0/0 | - | 38969.03 | FAIL(day 1 scenic_min=415 > max=330; day 2 scenic_min=373 > max=330; day 3 scenic_min=420 > max=330) |

## Pure LLM Dual-Metric Comparison (Live)

| Metric | Value |
| :--- | :--- |
| Label | Live |
| Compared / OK / Error Cases | 5 / 5 / 0 |
| Avg Pure LLM Hallucination Rate | 22.88% |
| Avg Pure LLM Grounded Rate | 77.12% |
| Pure LLM Zero-Violation Rate | 20.00% |
| Avg Transit/Stop (Pure vs TripAgent) | 42.02 vs 45.08 min |
| Same-Set Transit Saved (5 cases) | 24.22% |
| Total Same-Set Error Violations Eliminated | 18 |

## LLM-as-a-Judge Pairwise Evaluation (Live)

| Metric | Value |
| :--- | :--- |
| Label | Live |
| Judged / OK Cases | 5 / 5 |
| TripAgent Wins / Pure LLM Wins / Ties | 4 / 1 / 0 |
| Avg Overall Score (TripAgent vs Pure LLM) | 3.25 vs 2.75 |