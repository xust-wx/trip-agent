# L2 End-to-End Evaluation Report (22 Cases)

> **Run Mode**: `mock` (Simulated (Mock)) | **AMap**: `auto` | **Model**: `mock` | **Cases**: `eval/l2_cases.json` | **Generated**: `2026-12-08T03:03:33+00:00`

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
| Latency (Avg / P95 / Max) | 750.68 / 1370.88 / 1422.06 ms | Reported |
| Tokens / Cache Hit / Speedup | 40749 / 14.12% / 2.22x | Reported |

## Per-Case Breakdown

| ID | City | Category | Mode | HITL | Grounded | Err/Warn | Edit/Lineage/Block | Time (ms) | Status |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- | :---: | :--- |
| L2-01 | 北京 | entry_a_standard | mock | 1 (hitl2) | 100% | 0/0 | - | 569.15 | PASS |
| L2-02 | 杭州 | entry_a_custom_poi | mock | 2 (hitl2->hitl2) | 100% | 0/0 | zero_dup:OK | 500.51 | PASS |
| L2-03 | 成都 | entry_a_standard | mock | 1 (hitl2) | 100% | 0/0 | - | 643.37 | PASS |
| L2-04 | 西安 | entry_a_standard | mock | 1 (hitl2) | 100% | 0/0 | - | 725.86 | PASS |
| L2-05 | 厦门 | entry_a_standard | mock | 1 (hitl2) | 100% | 0/0 | - | 645.87 | PASS |
| L2-06 | 上海 | entry_a_closure | mock | 1 (hitl2) | 100% | 0/0 | - | 664.74 | PASS |
| L2-07 | 杭州 | entry_b_recommend | mock | 3 (hitl1->hitl1->hitl2) | 100% | 0/0 | - | 963.80 | PASS |
| L2-08 | 北京 | museum_closure | mock | 1 (hitl2) | 100% | 0/0 | - | 720.58 | PASS |
| L2-09 | 杭州 | far_future_weather | mock | 1 (hitl2) | 100% | 0/0 | - | 631.47 | PASS |
| L2-10 | 杭州 | budget_constraint | mock | 1 (hitl2) | 100% | 0/0 | - | 733.71 | PASS |
| L2-11 | 北京 | infeasible_conflict | mock | 1 (hitl2) | 100% | 1/0 | - | 538.45 | PASS |
| L2-12 | 杭州 | entry_b_partial_replan | mock | 2 (hitl1->hitl2) | 100% | 0/0 | edit:OK/frozen | 1143.35 | PASS |
| L2-13 | 杭州 | partial_edit_freeze | mock | 1 (hitl2) | 100% | 0/0 | edit:OK/frozen | 957.18 | PASS |
| L2-14 | 北京 | partial_edit_add | mock | 1 (hitl2) | 100% | 0/0 | edit:OK/frozen | 858.31 | PASS |
| L2-15 | 杭州 | partial_edit_remove | mock | 1 (hitl2) | 100% | 0/0 | edit:OK/frozen | 874.37 | PASS |
| L2-16 | 杭州 | partial_edit_hotel | mock | 1 (hitl2) | 100% | 0/0 | edit:OK | 984.60 | PASS |
| L2-17 | 杭州 | restart_trip | mock | 3 (hitl2->hitl1->hitl2) | 100% | 0/0 | lineage:OK | 1382.86 | PASS |
| L2-18 | 北京 | restart_trip | mock | 3 (hitl2->hitl1->hitl2) | 100% | 0/0 | lineage:OK | 1422.06 | PASS |
| L2-19 | 东京 | unsupported_region | mock | 0 (-) | N/A | 0/0 | block:OK | 74.14 | PASS |
| L2-20 | 曼谷 | unsupported_region | mock | 0 (-) | N/A | 0/0 | block:OK | 68.12 | PASS |
| L2-21 | 北京 | return_hub | mock | 1 (hitl2) | 100% | 0/0 | - | 726.70 | PASS |
| L2-22 | 上海 | hitl2_single_worker_revise | mock | 2 (hitl2->hitl2) | 100% | 0/0 | - | 685.77 | PASS |