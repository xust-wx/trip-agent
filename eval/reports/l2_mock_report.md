# L2 End-to-End Evaluation Report (22 Cases)

> **Run Mode**: `mock` (Simulated (Mock)) | **AMap**: `auto` | **Model**: `mock` | **Cases**: `eval/l2_cases.json` | **Generated**: `2026-12-08T03:23:06+00:00`

## Summary Metrics & Gate Targets

| Metric | Value | Gate Target |
| :--- | :--- | :--- |
| Total / Passed / Failed | 22 / 22 / 0 | Pass Rate = 100.00% (100.00%) |
| Cities Covered | 上海, 东京, 北京, 厦门, 成都, 曼谷, 杭州, 西安 | >= 6 cities |
| Itinerary Grounded Rate | 100.00% | == 100.00% |
| Recall Grounded Rate | 84.13% | Reported |
| Feasible Zero-Violation Rate (19 cases) | 100.00% | >= 95.00% |
| Edit Intent Fulfillment (5 cases) | 100.00% | >= 95.00% |
| Edit Zero-Regression Rate | 100.00% | >= 95.00% |
| Edit Frozen-Days Preserved | 100.00% | == 100.00% |
| Zero-Dup-LLM Recovery Verified | True | True |
| Restart Lineage Verified | True | True |
| Out-of-Scope Blocked | True | True |
| Latency (Avg / P95 / Max) | 714.39 / 1258.17 / 1391.67 ms | Reported |
| Tokens / Cache Hit / Speedup | 40749 / 14.12% / 2.26x | Reported |

## Per-Case Breakdown

| ID | City | Category | Mode | HITL | Grounded | Err/Warn | Edit/Lineage/Block | Time (ms) | Status |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- | :---: | :--- |
| L2-01 | 北京 | entry_a_standard | mock | 1 (hitl2) | 100% | 0/0 | - | 495.54 | PASS |
| L2-02 | 杭州 | entry_a_custom_poi | mock | 2 (hitl2->hitl2) | 100% | 0/0 | zero_dup:OK | 489.72 | PASS |
| L2-03 | 成都 | entry_a_standard | mock | 1 (hitl2) | 100% | 0/0 | - | 686.37 | PASS |
| L2-04 | 西安 | entry_a_standard | mock | 1 (hitl2) | 100% | 0/0 | - | 592.02 | PASS |
| L2-05 | 厦门 | entry_a_standard | mock | 1 (hitl2) | 100% | 0/0 | - | 626.52 | PASS |
| L2-06 | 上海 | entry_a_closure | mock | 1 (hitl2) | 100% | 0/0 | - | 660.83 | PASS |
| L2-07 | 杭州 | entry_b_recommend | mock | 3 (hitl1->hitl1->hitl2) | 100% | 0/0 | - | 870.09 | PASS |
| L2-08 | 北京 | museum_closure | mock | 1 (hitl2) | 100% | 0/0 | - | 600.46 | PASS |
| L2-09 | 杭州 | far_future_weather | mock | 1 (hitl2) | 100% | 0/0 | - | 599.76 | PASS |
| L2-10 | 杭州 | budget_constraint | mock | 1 (hitl2) | 100% | 0/0 | - | 736.20 | PASS |
| L2-11 | 北京 | infeasible_conflict | mock | 1 (hitl2) | 100% | 1/0 | - | 536.11 | PASS |
| L2-12 | 杭州 | entry_b_partial_replan | mock | 2 (hitl1->hitl2) | 100% | 0/0 | edit:OK/frozen | 981.34 | PASS |
| L2-13 | 杭州 | partial_edit_freeze | mock | 1 (hitl2) | 100% | 0/0 | edit:OK/frozen | 966.48 | PASS |
| L2-14 | 北京 | partial_edit_add | mock | 1 (hitl2) | 100% | 0/0 | edit:OK/frozen | 825.51 | PASS |
| L2-15 | 杭州 | partial_edit_remove | mock | 1 (hitl2) | 100% | 0/0 | edit:OK/frozen | 753.98 | PASS |
| L2-16 | 杭州 | partial_edit_hotel | mock | 1 (hitl2) | 100% | 0/0 | edit:OK | 981.46 | PASS |
| L2-17 | 杭州 | restart_trip | mock | 3 (hitl2->hitl1->hitl2) | 100% | 0/0 | lineage:OK | 1391.67 | PASS |
| L2-18 | 北京 | restart_trip | mock | 3 (hitl2->hitl1->hitl2) | 100% | 0/0 | lineage:OK | 1272.73 | PASS |
| L2-19 | 东京 | unsupported_region | mock | 0 (-) | N/A | 0/0 | block:OK | 82.73 | PASS |
| L2-20 | 曼谷 | unsupported_region | mock | 0 (-) | N/A | 0/0 | block:OK | 69.34 | PASS |
| L2-21 | 北京 | return_hub | mock | 1 (hitl2) | 100% | 0/0 | - | 720.54 | PASS |
| L2-22 | 上海 | hitl2_single_worker_revise | mock | 2 (hitl2->hitl2) | 100% | 0/0 | - | 777.07 | PASS |