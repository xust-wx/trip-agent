# TripAgent 2.0 Phase 2（确定性时空优化引擎、Critic 闭环与 L1 评测）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建 TripAgent 2.0 核心神经符号壁垒——酒店重心选址、容量均衡与闭馆/雨天感知空间聚类分天、单日精确 TSPTW 求解、餐次 Top-3 真实测距插入与时间窗闭环复核、返程日枢纽衔接、价格置信度分级 Hard-Constraint Critic + 有界 Local Repair、局部重规划引擎（Partial Replan）以及 22 场景 L1 多基线离线评测套件。

**Architecture:** 在 `backend/src/trip_agent/optimizer/` 内按算法职责拆分为 6 个纯确定性高内聚模块（`hotel_anchor.py`、`clustering.py`、`tsptw.py`、`meals.py`、`critic.py`、`engine.py`），复用 Phase 1 的 `MapService`（高德 MCP/Mock 与 Haversine 降级）和 `schemas/models.py`；仅对核心景点 + 锚定酒店（+ 返程枢纽）请求 $N \times N$ 矩阵，餐饮候选池先做 Haversine Top-3 粗筛再按需查真实路网；在 `eval/` 提供零 LLM 成本的 L1 22 场景评测与 `Greedy / Recall` 多基线对比脚本并接入 `pytest` 回归门禁。

**Tech Stack:** Python 3.13 (`>=3.11`), Pydantic v2, numpy, pytest, pytest-asyncio, ruff (`line-length = 100`, `E501` enabled).

**Spec:** [docs/superpowers/specs/2026-12-03-trip-agent-redesign-design.md](file:///D:/Code/Projects/PyProjects/trip-agent/docs/superpowers/specs/2026-12-03-trip-agent-redesign-design.md)

---

## Global Constraints

- 算法全确定性纯 Python/NumPy 实现，不引入重型外部二进制求解器（如 OR-Tools），单次常规行程求解 `< 500ms`。
- 酒店重心补查阈值：最近候选酒店距景点优先级加权几何重心 `> 6.0 km` 时，补发 1 次 `map_service.search_around(centroid, keywords="酒店", radius_m=6000)`。
- 矩阵配额优化：全量 $N \times N$ 矩阵仅覆盖已确认核心景点 + 1 锚定酒店（+ 返程枢纽，若有）；候选餐厅池绝不进全量矩阵，每个餐次先用 Haversine 粗筛 Top-3 再查真实路段耗时。
- 节奏容量预算：`relaxed` ≤ 330 min（5.5h）、`balanced` ≤ 420 min（7.0h）、`intensive` ≤ 510 min（8.5h）。
- 单日 TSPTW：$m \le 10$ 采用精确分支定界/状态压缩 DP 最小化 `总真实通勤 + 0.5 × 等待开门时间`；$m > 10$ 降级为时间窗感知贪心插入 + 2-opt 局部搜索。
- 返程日衔接：若 `TripRequest.return_departure_minute` 非空，第 $D$ 天有效截止时间为 `min(day_end_minute, return_departure_minute - 90)`，且终点锚定到返程枢纽。
- 餐次窗口：午餐 `11:30–13:30`（`690–810`），晚餐 `17:30–20:00`（`1050–1200`）；时间窗冲突时按「换次优近邻餐厅 → 弹性压缩相邻景点时长 ≤15% → 安全跳过记提示」三级回退。
- Critic 与 Local Repair：最多修复 2 轮；`BUDGET_EXCEEDED` 仅当高/中置信价格占比 `>= 0.5` 且超预算 `> 15%` 时报 `error`，其余仅报 `warning`；降本顺序固定为「换低价酒店/餐厅 → 替换高门票非必去景点 → 绝不删 `must_visit` 必去景点」。
- 局部重规划不变量：单日/多日局部修改严禁改动未涉及天数 `DayPlan`；`replace_hotel` 保持各天景点集合与访问顺序不变，仅重算每日首尾酒店通勤与时间窗复核。
- L1 验收退出门槛（Spec §7）：`Itinerary Grounded Rate == 100%`、可行场景 `Zero-Violation Rate >= 95%`、相对 `Recall` 与 `Greedy` 基线均显著节省通勤、单次求解 `< 500ms`。
- 代码质量：全套 `pytest`、`ruff check src tests scripts eval`、`ruff format --check src tests scripts eval` 全部零错误通过。

## Review Focus

以下 5 类高危边界场景已逐一绑定至对应 Task 的单元测试中钉死：
1. **不可解硬冲突防死循环与诚实放行**：仅玩周一 1 天却强制必去周一闭馆的故宫博物院，Critic + Repair 必须在最多 2 轮后终止，保留必去景点不静默删除，并保留明确 `CLOSED_ON_WEEKDAY` 冲突记录 → 由 **Task 5** 钉死。
2. **餐次插入挤爆下午闭馆博物馆**：插入午餐后导致下午 17:00 闭馆的博物馆离开时间越过闭馆线，时间窗复核必须自动换近邻餐厅或压缩 ≤15% 停留时长，绝不放行 `OUTSIDE_OPEN_WINDOW` → 由 **Task 4** 钉死。
3. **返程日高铁时间窗截断**：最后一天 `return_departure_minute=960`（16:00），扣除 90 分钟预留缓冲后截止 `14:30`，当日最后站点离开加赴枢纽通勤不得超过 `14:30` → 由 **Task 3 & Task 6** 钉死。
4. **低置信估算价格误触发预算删点**：所有站点均为 `price_confidence="low"` 且表面超预算 30% 时，Critic 仅输出 `warning`，不得触发 `Local Repair` 删减景点 → 由 **Task 5** 钉死。
5. **更换锚定酒店的局部重规划不变量**：`EditPatch(replace_hotel=...)` 仅更新每日首尾酒店通勤与时间轴，各天核心景点 ID 顺序与替换前必须 100% 一致 → 由 **Task 6** 钉死。

---

## File Structure

| 文件 | 动作 | 职责 |
| :--- | :--- | :--- |
| `backend/src/trip_agent/optimizer/hotel_anchor.py` | Create | 景点优先级加权重心计算、酒店距重心+评分+预算排序、>6km 周边补查 |
| `backend/src/trip_agent/optimizer/clustering.py` | Create | 容量约束平衡 K-Medoids 分天 + 闭馆/雨天 2-Swap 修复 |
| `backend/src/trip_agent/optimizer/tsptw.py` | Create | 单日精确分支定界 TSPTW（$m \le 10$）+ 贪心插入/2-opt 降级（$m > 10$）+ 返程枢纽衔接 |
| `backend/src/trip_agent/optimizer/meals.py` | Create | 忌口/偏好过滤、午晚餐窗 Haversine Top-3 粗筛、真实测距试插与时间窗闭环复核 |
| `backend/src/trip_agent/optimizer/critic.py` | Create | 6 类硬/软约束 Critic、价格置信度分级预算评估、有界 Local Repair |
| `backend/src/trip_agent/optimizer/engine.py` | Create | 统一 `optimize_itinerary`、局部重规划 `apply_partial_replan`、Greedy/Recall 多基线计算 |
| `backend/src/trip_agent/optimizer/__init__.py` | Modify | 导出优化引擎核心入口、结果模型与子组件 |
| `eval/l1_cases.json` | Create | 22 个覆盖国内 6 城与全部约束陷阱的 L1 黄金评测用例（含 5 个局部修改场景） |
| `eval/run_l1_eval.py` | Create | L1 多基线离线评测脚本（输出 JSON 与 Markdown 量化报表） |
| `backend/tests/test_optimizer_hotel_and_clustering.py` | Create | Task 1 & Task 2 单元测试 |
| `backend/tests/test_optimizer_tsptw.py` | Create | Task 3 单元测试（含精确解最优性、>10 点降级、返程枢纽截断） |
| `backend/tests/test_optimizer_meals.py` | Create | Task 4 单元测试（含忌口过滤、Top-3 配额、午后闭馆挤压复核） |
| `backend/tests/test_optimizer_critic_and_repair.py` | Create | Task 5 单元测试（含不可解闭馆放行、低置信预算不删点、高置信有序降本） |
| `backend/tests/test_optimizer_engine_and_replan.py` | Create | Task 6 单元测试（含端到端优化、局部修改冻结不变量、换酒店保序） |
| `backend/tests/test_l1_eval_suite.py` | Create | Task 7 L1 22 场景自动化评测退出标准门禁测试 |

---

### Task 1: 酒店重心选址与超距周边补查（`hotel_anchor.py`）

**Files:**
- Create: `backend/src/trip_agent/optimizer/hotel_anchor.py`
- Test: `backend/tests/test_optimizer_hotel_and_clustering.py`

**Interfaces:**
- Consumes: `GeoPoint`, `GroundedPOI`, `BudgetScope`, `MapService`
- Produces:
  - `weighted_geo_centroid(pois: list[GroundedPOI]) -> GeoPoint`
  - `rank_hotels_by_centroid(hotels: list[GroundedPOI], pois: list[GroundedPOI], budget_cny: float | None = None, days: int = 1, budget_scope: BudgetScope = "total", traveler_count: int = 1) -> tuple[list[GroundedPOI], float]`（返回排序后酒店列表及最近酒店距重心 km；空列表返回 `([], float("inf"))`）
  - `async def select_or_enrich_hotels(map_service: MapService, pois: list[GroundedPOI], candidate_hotels: list[GroundedPOI], city: str, budget_cny: float | None = None, days: int = 1, budget_scope: BudgetScope = "total", traveler_count: int = 1) -> list[GroundedPOI]`（最近距离 `> 6.0 km` 时触发 1 次 `map_service.search_around(centroid, keywords="酒店", radius_m=6000)` 补查并去重重排）

- [ ] **Step 1: Write the failing test**

Create `backend/tests/test_optimizer_hotel_and_clustering.py`:
```python
from __future__ import annotations

from pathlib import Path

import pytest

from trip_agent.core import Settings
from trip_agent.mcp_client import MapService
from trip_agent.optimizer.hotel_anchor import (
    rank_hotels_by_centroid,
    select_or_enrich_hotels,
    weighted_geo_centroid,
)
from trip_agent.schemas import GeoPoint, GroundedPOI


def _make_poi(pid: str, name: str, lng: float, lat: float, priority: int = 3, **kw: object) -> GroundedPOI:
    return GroundedPOI(
        poi_id=pid,
        name=name,
        city="北京",
        location=GeoPoint(lng=lng, lat=lat),
        priority=priority,
        **kw,  # type: ignore[arg-type]
    )


def test_weighted_centroid_and_hotel_ranking() -> None:
    pois = [
        _make_poi("P1", "故宫", 116.397, 39.918, priority=5),
        _make_poi("P2", "天安门", 116.397, 39.904, priority=5),
        _make_poi("P3", "颐和园", 116.275, 40.000, priority=1),
    ]
    c = weighted_geo_centroid(pois)
    # 高优先级在市中心，重心应明显靠近故宫而非颐和园
    assert c.haversine_km(pois[0].location) < 3.0

    near_h = _make_poi("H1", "近处酒店", 116.405, 39.914, category="hotel", rating=4.8, estimated_cost_cny=450)
    far_h = _make_poi("H2", "郊区酒店", 116.200, 40.080, category="hotel", rating=4.9, estimated_cost_cny=450)
    ranked, min_km = rank_hotels_by_centroid([far_h, near_h], pois)
    assert ranked[0].poi_id == "H1"
    assert min_km < 2.0


@pytest.mark.asyncio
async def test_select_or_enrich_hotels_triggers_around_search_when_over_6km(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "h.db")))
    pois = [_make_poi("P1", "故宫", 116.397, 39.918, priority=5)]
    far_only = [
        _make_poi("H_FAR", "远郊酒店", 116.150, 40.100, category="hotel", rating=4.9, estimated_cost_cny=500)
    ]
    enriched = await select_or_enrich_hotels(svc, pois, far_only, city="北京", days=3)
    # 距重心 > 6km 触发周边补查后，应找到故宫 6km 内的 Mock 酒店并排在远郊酒店之前
    assert len(enriched) >= 2
    assert enriched[0].poi_id != "H_FAR"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd d:\Code\Projects\PyProjects\trip-agent\backend && .\.venv\Scripts\python.exe -m pytest tests/test_optimizer_hotel_and_clustering.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'trip_agent.optimizer.hotel_anchor'`

- [ ] **Step 3: Implement `hotel_anchor.py`**

在 `backend/src/trip_agent/optimizer/hotel_anchor.py` 实现 `weighted_geo_centroid`、`rank_hotels_by_centroid` 与 `select_or_enrich_hotels`（补查走 `map_service.search_around(centroid, keywords="酒店", radius_m=6000)` 并将原始 dict 经 `map_service._raw_to_grounded` 或统一公开辅助转成 `GroundedPOI` 去重重排）。

- [ ] **Step 4: Run tests and ruff check**

Run: `cd d:\Code\Projects\PyProjects\trip-agent\backend && .\.venv\Scripts\python.exe -m pytest tests/test_optimizer_hotel_and_clustering.py -v && .\.venv\Scripts\ruff.exe check src tests`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/src/trip_agent/optimizer/hotel_anchor.py backend/tests/test_optimizer_hotel_and_clustering.py
git commit -m "feat(optimizer): add priority-weighted centroid hotel selection and >6km around enrichment"
```

---

### Task 2: 容量约束平衡 K-Medoids 分天 + 闭馆/雨天 2-Swap 修复（`clustering.py`）

**Files:**
- Create: `backend/src/trip_agent/optimizer/clustering.py`
- Modify: `backend/tests/test_optimizer_hotel_and_clustering.py`

**Interfaces:**
- Consumes: `GroundedPOI`, `PaceMode`
- Produces:
  - `PACE_CAPACITY_MIN: dict[PaceMode, int] = {"relaxed": 330, "balanced": 420, "intensive": 510}`
  - `DayContext` (dataclass): `day_index: int`, `date: str`, `weekday: int`, `is_rainy: bool = False`, `indoor_only: bool = False`, `day_end_minute: int = 1260`
  - `cluster_pois_into_days(pois: list[GroundedPOI], day_contexts: list[DayContext], pace: PaceMode = "balanced", duration_matrix_min: list[list[int]] | None = None, must_visit_names: list[str] | None = None) -> list[list[GroundedPOI]]`

- [ ] **Step 1: Write the failing test**

Append to `backend/tests/test_optimizer_hotel_and_clustering.py`:
```python
def test_clustering_avoids_closed_monday_and_assigns_indoor_to_rainy_day() -> None:
    from trip_agent.optimizer.clustering import DayContext, cluster_pois_into_days

    pois = [
        _make_poi("M1", "故宫博物院", 116.397, 39.918, priority=5, category="museum", closed_weekdays=[0], indoor=True, suggested_duration_min=180),
        _make_poi("M2", "国家博物馆", 116.401, 39.905, priority=4, category="museum", closed_weekdays=[0], indoor=True, suggested_duration_min=150),
        _make_poi("O1", "颐和园", 116.275, 40.000, priority=4, category="nature", indoor=False, suggested_duration_min=180),
        _make_poi("O2", "圆明园", 116.300, 40.008, priority=3, category="nature", indoor=False, suggested_duration_min=150),
        _make_poi("I1", "798艺术区", 116.496, 39.984, priority=3, category="museum", indoor=True, suggested_duration_min=120),
    ]
    # Day 1: 周一晴天; Day 2: 周二大雨
    days = [
        DayContext(day_index=1, date="2026-12-07", weekday=0, is_rainy=False),
        DayContext(day_index=2, date="2026-12-08", weekday=1, is_rainy=True),
    ]
    buckets = cluster_pois_into_days(pois, days, pace="balanced")
    assert len(buckets) == 2
    day1_ids = {p.poi_id for p in buckets[0]}
    day2_ids = {p.poi_id for p in buckets[1]}
    # 周一闭馆的 M1/M2 绝不能分到 Day 1（周一）
    assert "M1" not in day1_ids and "M2" not in day1_ids
    # 户外公园 O1/O2 应优先分到晴天 Day 1，室内博物馆分到雨天 Day 2
    assert "O1" in day1_ids and "O2" in day1_ids
    assert "M1" in day2_ids
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd d:\Code\Projects\PyProjects\trip-agent\backend && .\.venv\Scripts\python.exe -m pytest tests/test_optimizer_hotel_and_clustering.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'trip_agent.optimizer.clustering'`

- [ ] **Step 3: Implement `clustering.py`**

实现 Farthest-First 种子初始化 → 容量均衡 K-Medoids 迭代（优先高优先级、避闭馆星期、雨天室内亲和/室外惩罚、按 `PACE_CAPACITY_MIN[pace]` 平衡每日时长）→ 跨天单点 Move & 2-Swap 约束修复，保证复杂度 $O(I \cdot N \cdot D + N^2)$ 且完全确定性。

- [ ] **Step 4: Run tests and ruff check**

Run: `cd d:\Code\Projects\PyProjects\trip-agent\backend && .\.venv\Scripts\python.exe -m pytest tests/test_optimizer_hotel_and_clustering.py -v && .\.venv\Scripts\ruff.exe check src tests`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/src/trip_agent/optimizer/clustering.py backend/tests/test_optimizer_hotel_and_clustering.py
git commit -m "feat(optimizer): add capacitated balanced K-Medoids clustering with 2-Swap constraint repair"
```

---

### Task 3: 单日精确 TSPTW 求解器、大点数启发式降级与返程日枢纽衔接（`tsptw.py`）

**Files:**
- Create: `backend/src/trip_agent/optimizer/tsptw.py`
- Test: `backend/tests/test_optimizer_tsptw.py`

**Interfaces:**
- Consumes: `GroundedPOI`, `ScheduledStop`, `TransitLeg`, `TransportMode`, `TimeWindow`
- Produces:
  - `DistanceFn = Callable[[GroundedPOI, GroundedPOI], tuple[int, int]]`（返回 `(distance_m, duration_min)`）
  - `DayScheduleResult` (dataclass): `stops: list[ScheduledStop]`, `total_transit_min: int`, `total_distance_m: int`, `return_leg: TransitLeg | None`, `feasible: bool`, `dropped_pois: list[GroundedPOI]`
  - `solve_day_tsptw(pois: list[GroundedPOI], distance_fn: DistanceFn, start_minute: int, end_minute: int, mode: TransportMode = "transit", start_anchor: GroundedPOI | None = None, end_anchor: GroundedPOI | None = None, leg_source: Literal["amap_mcp", "mock", "haversine_fallback"] = "mock", must_visit_ids: set[str] | None = None) -> DayScheduleResult`

- [ ] **Step 1: Write the failing test**

Create `backend/tests/test_optimizer_tsptw.py`:
```python
from __future__ import annotations

import time

from trip_agent.optimizer.tsptw import solve_day_tsptw
from trip_agent.schemas import GeoPoint, GroundedPOI, TimeWindow


def _poi(pid: str, lng: float, lat: float, open_s: str, close_s: str, dur: int = 90, priority: int = 3) -> GroundedPOI:
    return GroundedPOI(
        poi_id=pid,
        name=pid,
        city="北京",
        location=GeoPoint(lng=lng, lat=lat),
        open_window=TimeWindow.from_hhmm(open_s, close_s),
        suggested_duration_min=dur,
        priority=priority,
    )


def _euclid_dist(a: GroundedPOI, b: GroundedPOI) -> tuple[int, int]:
    km = a.location.haversine_km(b.location)
    return round(km * 1200), max(5, round(km * 4)) if km > 0.05 else 0


def test_exact_tsptw_respects_tight_morning_window_and_saves_transit() -> None:
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=0)
    # A 靠近酒店但只开到 11:30；B 较远但开到 21:00；C 在 A 与 B 之间
    a = _poi("A_MORNING", 116.41, 39.91, "09:00", "11:30", dur=90, priority=5)
    b = _poi("B_FAR", 116.50, 39.98, "09:00", "21:00", dur=90, priority=4)
    c = _poi("C_MID", 116.45, 39.94, "09:00", "20:00", dur=90, priority=4)

    res = solve_day_tsptw(
        pois=[b, c, a],
        distance_fn=_euclid_dist,
        start_minute=540,
        end_minute=1200,
        start_anchor=hotel,
        end_anchor=hotel,
    )
    assert res.feasible is True
    assert [s.poi.poi_id for s in res.stops] == ["A_MORNING", "C_MID", "B_FAR"]
    assert res.stops[0].departure_minute <= a.open_window.close_minute


def test_return_day_hub_cutoff_drops_low_priority_overtime_stop() -> None:
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=0)
    hub = _poi("BJ_SOUTH", 116.38, 39.86, "00:00", "23:59", dur=0)
    p1 = _poi("MUST_1", 116.40, 39.92, "09:00", "17:00", dur=180, priority=5)
    p2 = _poi("OPT_2", 116.41, 39.88, "09:00", "18:00", dur=180, priority=2)

    # 返程高铁 16:00（960），扣除 90 分钟预留缓冲 -> 有效截止 14:30（870）
    res = solve_day_tsptw(
        pois=[p1, p2],
        distance_fn=_euclid_dist,
        start_minute=540,
        end_minute=870,
        start_anchor=hotel,
        end_anchor=hub,
        must_visit_ids={"MUST_1"},
    )
    assert res.feasible is True
    assert [s.poi.poi_id for s in res.stops] == ["MUST_1"]
    assert [p.poi_id for p in res.dropped_pois] == ["OPT_2"]
    assert res.return_leg is not None
    assert res.stops[-1].departure_minute + res.return_leg.duration_min <= 870


def test_large_point_set_uses_heuristic_under_100ms() -> None:
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=0)
    pois = [
        _poi(f"P{i}", 116.35 + i * 0.01, 39.90 + (i % 3) * 0.01, "08:00", "22:00", dur=40)
        for i in range(12)
    ]
    t0 = time.perf_counter()
    res = solve_day_tsptw(
        pois=pois, distance_fn=_euclid_dist, start_minute=540, end_minute=1320, start_anchor=hotel
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert len(res.stops) >= 10
    assert elapsed_ms < 100.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd d:\Code\Projects\PyProjects\trip-agent\backend && .\.venv\Scripts\python.exe -m pytest tests/test_optimizer_tsptw.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'trip_agent.optimizer.tsptw'`

- [ ] **Step 3: Implement `tsptw.py`**

实现精确分支定界（$m \le 10$，带状态支配剪枝、时间窗闭馆/超时剪枝、不可行时自动退化求保必去最大可行子集并将挤出点放入 `dropped_pois`）与大点数（$m > 10$）时间窗感知贪心插入 + 2-opt 局部搜索，目标函数精确最小化 `total_transit_min + 0.5 * total_wait_min`。

- [ ] **Step 4: Run tests and ruff check**

Run: `cd d:\Code\Projects\PyProjects\trip-agent\backend && .\.venv\Scripts\python.exe -m pytest tests/test_optimizer_tsptw.py -v && .\.venv\Scripts\ruff.exe check src tests`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/src/trip_agent/optimizer/tsptw.py backend/tests/test_optimizer_tsptw.py
git commit -m "feat(optimizer): add exact Branch-and-Bound TSPTW solver, >10 heuristic and return-hub cutoff"
```

---

### Task 4: 午/晚餐 Top-3 粗筛、真实测距试插与时间窗闭环复核（`meals.py`）

**Files:**
- Create: `backend/src/trip_agent/optimizer/meals.py`
- Test: `backend/tests/test_optimizer_meals.py`

**Interfaces:**
- Consumes: `GroundedPOI`, `ScheduledStop`, `TransitLeg`, `TransportMode`, `MapService`
- Produces:
  - `LUNCH_WINDOW = (690, 810)`、`DINNER_WINDOW = (1050, 1200)`
  - `filter_restaurants_by_dietary(restaurants: list[GroundedPOI], dietary_restrictions: list[str], meal_preference: str | None = None) -> list[GroundedPOI]`
  - `async def insert_meals_into_day(day_stops: list[ScheduledStop], candidate_restaurants: list[GroundedPOI], used_restaurant_ids: set[str], map_service: MapService, mode: TransportMode, city: str, day_start_minute: int, day_end_minute: int, start_anchor: GroundedPOI | None, end_anchor: GroundedPOI | None, dietary_restrictions: list[str] | None = None, meal_preference: str | None = None) -> tuple[list[ScheduledStop], int, int, list[str]]`（返回更新后 stops、总通勤分钟、总距离米、备注/warning 列表；并原地更新 `used_restaurant_ids` 避免跨天重复推荐）

- [ ] **Step 1: Write the failing test**

Create `backend/tests/test_optimizer_meals.py`:
```python
from __future__ import annotations

from pathlib import Path

import pytest

from trip_agent.core import Settings
from trip_agent.mcp_client import MapService
from trip_agent.optimizer.meals import filter_restaurants_by_dietary, insert_meals_into_day
from trip_agent.schemas import GeoPoint, GroundedPOI, ScheduledStop, TimeWindow


def test_dietary_filter_excludes_spicy_and_prioritizes_preference() -> None:
    spicy = GroundedPOI(
        poi_id="F1", name="蜀九香火锅", city="成都", location=GeoPoint(lng=104.04, lat=30.65),
        category="food", raw_metadata={"type": "餐饮服务;中餐厅;川味火锅"},
    )
    mild = GroundedPOI(
        poi_id="F2", name="洞子口凉粉", city="成都", location=GeoPoint(lng=104.07, lat=30.67),
        category="food", raw_metadata={"type": "餐饮服务;小吃快餐"},
    )
    filtered = filter_restaurants_by_dietary([spicy, mild], dietary_restrictions=["不吃辣"])
    assert [r.poi_id for r in filtered] == ["F2"]

    pref = filter_restaurants_by_dietary([mild, spicy], dietary_restrictions=[], meal_preference="火锅")
    assert pref[0].poi_id == "F1"


@pytest.mark.asyncio
async def test_meal_insertion_rechecks_afternoon_museum_close_window(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "meal.db")))
    foods = await svc.search_category_pois("北京", category="food", limit=5)

    # 上午 09:00-11:30 逛完故宫，下午 12:30-16:30 逛国家博物馆（17:00 闭馆）
    # 插入 60 分钟午餐 + 路途后非常紧凑，必须保证国家博物馆离开时间 <= 17:00 (1020)
    morning_poi = GroundedPOI(
        poi_id="MOCK_BJ_001", name="故宫博物院", city="北京",
        location=GeoPoint(lng=116.397026, lat=39.918058),
        category="museum", open_window=TimeWindow.from_hhmm("08:30", "17:00"),
        suggested_duration_min=150, priority=5,
    )
    afternoon_museum = GroundedPOI(
        poi_id="MOCK_BJ_004", name="中国国家博物馆", city="北京",
        location=GeoPoint(lng=116.401394, lat=39.905212),
        category="museum", open_window=TimeWindow.from_hhmm("09:00", "17:00"),
        suggested_duration_min=240, priority=4,
    )
    skeleton = [
        ScheduledStop(poi=morning_poi, arrival_minute=540, departure_minute=690),
        ScheduledStop(poi=afternoon_museum, arrival_minute=720, departure_minute=960),
    ]
    used: set[str] = set()
    updated, _, _, _ = await insert_meals_into_day(
        day_stops=skeleton,
        candidate_restaurants=foods,
        used_restaurant_ids=used,
        map_service=svc,
        mode="transit",
        city="北京",
        day_start_minute=540,
        day_end_minute=1260,
        start_anchor=None,
        end_anchor=None,
    )
    lunch_stops = [s for s in updated if s.meal_slot == "lunch"]
    assert len(lunch_stops) == 1
    museum_stop = next(s for s in updated if s.poi.poi_id == "MOCK_BJ_004")
    assert museum_stop.departure_minute <= 1020
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd d:\Code\Projects\PyProjects\trip-agent\backend && .\.venv\Scripts\python.exe -m pytest tests/test_optimizer_meals.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'trip_agent.optimizer.meals'`

- [ ] **Step 3: Implement `meals.py`**

实现 `filter_restaurants_by_dietary` 与 `insert_meals_into_day`：针对午餐/晚餐窗口确定最优插槽 → Haversine 粗筛 Top-3 未重复餐厅 → 仅对 Top-3 调 `map_service.get_route` 获取真实通勤 → 插入后重算全天时间轴复核所有后续站点 `open_window.close_minute` 与 `day_end_minute` → 冲突时按「换次优近邻餐厅 → 弹性压缩相邻景点时长 ≤15% → 跳过该餐次记录提示」三级闭环处理。

- [ ] **Step 4: Run tests and ruff check**

Run: `cd d:\Code\Projects\PyProjects\trip-agent\backend && .\.venv\Scripts\python.exe -m pytest tests/test_optimizer_meals.py -v && .\.venv\Scripts\ruff.exe check src tests`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/src/trip_agent/optimizer/meals.py backend/tests/test_optimizer_meals.py
git commit -m "feat(optimizer): add Top-3 Haversine meal insertion with afternoon time-window recheck"
```

---

### Task 5: 价格置信度分级 Hard-Constraint Critic 与有界 Local Repair（`critic.py`）

**Files:**
- Create: `backend/src/trip_agent/optimizer/critic.py`
- Test: `backend/tests/test_optimizer_critic_and_repair.py`

**Interfaces:**
- Consumes: `TripRequest`, `DayPlan`, `WeatherDay`, `GroundedPOI`, `ConstraintViolation`
- Produces:
  - `CostBreakdown` (dataclass): `land_cost_cny: float`, `hotel_cost_cny: float`, `ticket_cost_cny: float`, `meal_cost_cny: float`, `transit_cost_cny: float`, `high_med_confidence_ratio: float`
  - `estimate_trip_cost(request: TripRequest, days: list[DayPlan], hotel_anchor: GroundedPOI | None) -> CostBreakdown`
  - `evaluate_itinerary(request: TripRequest, days: list[DayPlan], weather: list[WeatherDay], hotel_anchor: GroundedPOI | None = None) -> list[ConstraintViolation]`
  - `suggest_budget_downgrade(request: TripRequest, days: list[DayPlan], hotel_anchor: GroundedPOI | None, candidate_hotels: list[GroundedPOI], candidate_restaurants: list[GroundedPOI]) -> tuple[GroundedPOI | None, set[str], bool]`（按「换低价酒店 → 替换高门票非必去景点 → 绝不删 `must_visit`」返回 `(new_hotel, remove_poi_ids, changed)`）

- [ ] **Step 1: Write the failing test**

Create `backend/tests/test_optimizer_critic_and_repair.py`:
```python
from __future__ import annotations

from trip_agent.optimizer.critic import evaluate_itinerary, suggest_budget_downgrade
from trip_agent.schemas import (
    DayPlan,
    GeoPoint,
    GroundedPOI,
    ScheduledStop,
    TimeWindow,
    TripRequest,
    WeatherDay,
)


def _make_stop(pid: str, name: str, arr: int, dep: int, **kw: object) -> ScheduledStop:
    poi = GroundedPOI(
        poi_id=pid, name=name, city="北京", location=GeoPoint(lng=116.4, lat=39.9), **kw  # type: ignore[arg-type]
    )
    return ScheduledStop(poi=poi, arrival_minute=arr, departure_minute=dep)


def test_critic_flags_closed_weekday_overtime_rainy_and_must_visit_missing() -> None:
    req = TripRequest(
        destination="北京", days=1, start_date="2026-12-07", must_visit=["故宫博物院", "天坛公园"]
    )
    # 2026-12-07 是周一(weekday=0)，故宫周一闭馆；且安排了雨天纯户外 120min
    day = DayPlan(
        day_index=1,
        date="2026-12-07",
        weekday=0,
        stops=[
            _make_stop(
                "M1", "故宫博物院", 540, 720, category="museum",
                closed_weekdays=[0], open_window=TimeWindow.from_hhmm("08:30", "17:00"), indoor=False,
            ),
            _make_stop(
                "O1", "颐和园", 1100, 1290, category="nature",
                open_window=TimeWindow.from_hhmm("06:30", "19:00"), indoor=False, suggested_duration_min=190,
            ),
        ],
    )
    weather = [WeatherDay(date="2026-12-07", day_weather="大雨", is_rainy=True)]
    violations = evaluate_itinerary(req, [day], weather)
    codes = {v.code for v in violations}
    assert "CLOSED_ON_WEEKDAY" in codes
    assert "OUTSIDE_OPEN_WINDOW" in codes
    assert "DAY_OVERTIME" in codes
    assert "RAINY_OUTDOOR_CONFLICT" in codes
    assert "MUST_VISIT_MISSING" in codes


def test_low_confidence_budget_only_warns_while_high_confidence_triggers_ordered_downgrade() -> None:
    # 1. 低置信估算价格超预算 30% -> 仅 warning，不是 error
    req_low = TripRequest(destination="北京", days=2, start_date="2026-12-08", budget_cny=500)
    day_low = DayPlan(
        day_index=1, date="2026-12-08", weekday=1,
        stops=[_make_stop("P1", "景点A", 540, 660, estimated_cost_cny=700, price_confidence="low")],
    )
    v_low = evaluate_itinerary(req_low, [day_low], [])
    budget_v = [v for v in v_low if v.code == "BUDGET_EXCEEDED"]
    assert len(budget_v) == 1 and budget_v[0].severity == "warning"

    # 2. 高置信价格超预算 > 15% -> error，修复优先换便宜酒店、绝不删必去景点
    req_hi = TripRequest(
        destination="北京", days=2, start_date="2026-12-08", budget_cny=600, must_visit=["故宫博物院"]
    )
    expensive_h = GroundedPOI(
        poi_id="H_EXP", name="豪华酒店", city="北京", location=GeoPoint(lng=116.4, lat=39.9),
        category="hotel", estimated_cost_cny=900, price_source="amap_verified", price_confidence="high",
    )
    cheap_h = GroundedPOI(
        poi_id="H_CHEAP", name="经济酒店", city="北京", location=GeoPoint(lng=116.4, lat=39.9),
        category="hotel", estimated_cost_cny=300, price_source="amap_verified", price_confidence="high",
    )
    day_hi = DayPlan(
        day_index=1, date="2026-12-08", weekday=1,
        stops=[
            _make_stop(
                "M1", "故宫博物院", 540, 720, estimated_cost_cny=60,
                price_source="amap_verified", price_confidence="high", priority=5,
            )
        ],
    )
    v_hi = evaluate_itinerary(req_hi, [day_hi], [], hotel_anchor=expensive_h)
    assert any(v.code == "BUDGET_EXCEEDED" and v.severity == "error" for v in v_hi)

    new_h, drop_ids, changed = suggest_budget_downgrade(
        req_hi, [day_hi], expensive_h, [expensive_h, cheap_h], []
    )
    assert changed is True
    assert new_h is not None and new_h.poi_id == "H_CHEAP"
    assert "M1" not in drop_ids
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd d:\Code\Projects\PyProjects\trip-agent\backend && .\.venv\Scripts\python.exe -m pytest tests/test_optimizer_critic_and_repair.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'trip_agent.optimizer.critic'`

- [ ] **Step 3: Implement `critic.py`**

实现 `CostBreakdown`、`estimate_trip_cost`、`evaluate_itinerary`（覆盖全部 6 类违约与价格置信度分级）及 `suggest_budget_downgrade`（严格遵循先换低价酒店 → 再降高门票非必去景点 → 绝不删必去景点）。

- [ ] **Step 4: Run tests and ruff check**

Run: `cd d:\Code\Projects\PyProjects\trip-agent\backend && .\.venv\Scripts\python.exe -m pytest tests/test_optimizer_critic_and_repair.py -v && .\.venv\Scripts\ruff.exe check src tests`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/src/trip_agent/optimizer/critic.py backend/tests/test_optimizer_critic_and_repair.py
git commit -m "feat(optimizer): add confidence-aware Hard-Constraint Critic and ordered budget downgrade"
```

---

### Task 6: 统一优化引擎、有界 Repair、局部重规划与多基线对比（`engine.py`）

**Files:**
- Create: `backend/src/trip_agent/optimizer/engine.py`
- Modify: `backend/src/trip_agent/optimizer/__init__.py`
- Test: `backend/tests/test_optimizer_engine_and_replan.py`

**Interfaces:**
- Consumes: `hotel_anchor`, `clustering`, `tsptw`, `meals`, `critic`, `MapService`, `TripRequest`, `TripItinerary`, `EditPatch`, `BaselineMetrics`, `ItineraryMetrics`
- Produces:
  - `OptimizationResult` (Pydantic `BaseModel`): `itinerary: TripItinerary`, `repair_rounds: int`, `elapsed_ms: float`, `matrix_is_estimated: bool = False`
  - `async def optimize_itinerary(request: TripRequest, pois: list[GroundedPOI], map_service: MapService, weather: list[WeatherDay] | None = None, hotels: list[GroundedPOI] | None = None, restaurants: list[GroundedPOI] | None = None, selected_hotel: GroundedPOI | None = None, return_hub_poi: GroundedPOI | None = None, total_candidates: int | None = None) -> OptimizationResult`
  - `async def apply_partial_replan(itinerary: TripItinerary, patch: EditPatch, map_service: MapService, candidate_pois: list[GroundedPOI] | None = None, candidate_hotels: list[GroundedPOI] | None = None, candidate_restaurants: list[GroundedPOI] | None = None) -> OptimizationResult`
  - `compute_baselines(request: TripRequest, pois: list[GroundedPOI], dist_matrix: list[list[int]], dur_matrix: list[list[int]], index_map: dict[str, int], hotel_anchor: GroundedPOI | None, weather: list[WeatherDay]) -> list[BaselineMetrics]`

- [ ] **Step 1: Write the failing test**

Create `backend/tests/test_optimizer_engine_and_replan.py`:
```python
from __future__ import annotations

from pathlib import Path

import pytest

from trip_agent.core import Settings
from trip_agent.mcp_client import MapService
from trip_agent.optimizer import apply_partial_replan, optimize_itinerary
from trip_agent.schemas import EditPatch, TripRequest, WeatherDay


@pytest.mark.asyncio
async def test_optimize_itinerary_end_to_end_with_baselines_and_repair_cap(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "eng.db")))
    scenics = await svc.search_category_pois("北京", "scenic", limit=8)
    hotels = await svc.search_category_pois("北京", "hotel", limit=3)
    foods = await svc.search_category_pois("北京", "food", limit=4)

    # 2026-12-07 周一开始玩 3 天，含周一闭馆故宫/国博 + 周二雨天
    req = TripRequest(
        destination="北京",
        days=3,
        start_date="2026-12-07",
        must_visit=["故宫博物院", "颐和园"],
        pace="balanced",
    )
    weather = [
        WeatherDay(date="2026-12-07", day_weather="晴", is_rainy=False),
        WeatherDay(date="2026-12-08", day_weather="大雨", is_rainy=True),
        WeatherDay(date="2026-12-09", day_weather="晴", is_rainy=False),
    ]
    res = await optimize_itinerary(
        request=req, pois=scenics, map_service=svc, weather=weather, hotels=hotels, restaurants=foods
    )
    assert res.elapsed_ms < 500.0
    assert res.repair_rounds <= 2
    assert res.itinerary.hotel_anchor is not None
    assert len(res.itinerary.days) == 3
    assert res.itinerary.metrics.itinerary_grounded_rate == 1.0
    assert len(res.itinerary.metrics.baselines) == 2
    # 周一（Day 1）不得出现故宫博物院
    assert all(s.poi.name != "故宫博物院" for s in res.itinerary.days[0].stops)
    # 必去景点均被排入
    all_names = {s.poi.name for d in res.itinerary.days for s in d.stops}
    assert "故宫博物院" in all_names and "颐和园" in all_names

    # 不可解硬冲突（只玩周一 1 天却必去故宫）必须在 <=2 轮内诚实放行并报告违约，不静默删除
    impossible_req = TripRequest(
        destination="北京", days=1, start_date="2026-12-07", must_visit=["故宫博物院"]
    )
    imp_res = await optimize_itinerary(
        request=impossible_req,
        pois=[p for p in scenics if p.name == "故宫博物院"],
        map_service=svc,
        hotels=hotels,
        restaurants=foods,
    )
    assert imp_res.repair_rounds <= 2
    assert any(v.code == "CLOSED_ON_WEEKDAY" for v in imp_res.itinerary.violations)
    assert any(s.poi.name == "故宫博物院" for s in imp_res.itinerary.days[0].stops)


@pytest.mark.asyncio
async def test_partial_replan_freezes_untouched_days_and_preserves_order_on_hotel_swap(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "rep.db")))
    scenics = await svc.search_category_pois("杭州", "scenic", limit=7)
    hotels = await svc.search_category_pois("杭州", "hotel", limit=3)
    foods = await svc.search_category_pois("杭州", "food", limit=4)
    req = TripRequest(destination="杭州", days=3, start_date="2026-12-08", pace="balanced")

    base = await optimize_itinerary(
        request=req, pois=scenics, map_service=svc, hotels=hotels, restaurants=foods
    )
    orig_day1 = base.itinerary.days[0].model_dump()
    orig_day3 = base.itinerary.days[2].model_dump()

    # 1. 仅修改第 2 天（删掉第 2 天第一个非餐饮景点）-> 第 1、3 天必须原样冻结
    day2_scenic = next(s for s in base.itinerary.days[1].stops if s.meal_slot is None)
    patched = await apply_partial_replan(
        base.itinerary,
        EditPatch(target_days=[2], remove_poi_ids=[day2_scenic.poi.poi_id]),
        map_service=svc,
        candidate_pois=scenics,
        candidate_hotels=hotels,
        candidate_restaurants=foods,
    )
    assert patched.itinerary.days[0].model_dump() == orig_day1
    assert patched.itinerary.days[2].model_dump() == orig_day3
    assert all(s.poi.poi_id != day2_scenic.poi.poi_id for s in patched.itinerary.days[1].stops)

    # 2. 更换锚定酒店 -> 各天核心景点集合与顺序保持 100% 不变
    alt_hotel = next(h for h in hotels if h.poi_id != base.itinerary.hotel_anchor.poi_id)  # type: ignore[union-attr]
    orig_orders = [[s.poi.poi_id for s in d.stops] for d in base.itinerary.days]
    swapped = await apply_partial_replan(
        base.itinerary,
        EditPatch(replace_hotel=alt_hotel.name),
        map_service=svc,
        candidate_hotels=hotels,
    )
    assert swapped.itinerary.hotel_anchor is not None
    assert swapped.itinerary.hotel_anchor.poi_id == alt_hotel.poi_id
    assert [[s.poi.poi_id for s in d.stops] for d in swapped.itinerary.days] == orig_orders
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd d:\Code\Projects\PyProjects\trip-agent\backend && .\.venv\Scripts\python.exe -m pytest tests/test_optimizer_engine_and_replan.py -v`
Expected: FAIL with `ImportError: cannot import name 'optimize_itinerary' from 'trip_agent.optimizer'`

- [ ] **Step 3: Implement `engine.py` and export in `optimizer/__init__.py`**

实现 `optimize_itinerary`（全链路编排、有界 ≤2 轮 Local Repair、返程日 `return_departure_minute - 90` 截止、多基线指标聚合）、`apply_partial_replan`（未改动天冻结 + 换酒店保序仅重算首尾通勤）与 `compute_baselines`（`greedy_nearest_neighbor` 与 `recall_order`）。

- [ ] **Step 4: Run full backend test suite and ruff check**

Run: `cd d:\Code\Projects\PyProjects\trip-agent\backend && .\.venv\Scripts\python.exe -m pytest -v && .\.venv\Scripts\ruff.exe check src tests`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/src/trip_agent/optimizer/ backend/tests/test_optimizer_engine_and_replan.py
git commit -m "feat(optimizer): implement end-to-end optimizer engine, bounded repair, partial replan and baselines"
```

---

### Task 7: L1 22 场景黄金评测集、多基线评测脚本与验收门禁测试（`eval/`）

**Files:**
- Create: `eval/l1_cases.json`
- Create: `eval/run_l1_eval.py`
- Create: `backend/tests/test_l1_eval_suite.py`

**Interfaces:**
- Consumes: `MapService`, `optimize_itinerary`, `apply_partial_replan`, `TripRequest`, `EditPatch`, `WeatherDay`
- Produces:
  - `eval/l1_cases.json`：22 个黄金评测用例（覆盖 6 城：常规 2~4 天、周一/周二博物馆闭馆、雨天户外冲突、高/低置信预算、慢节奏/高强度、返程日枢纽时间窗、1 个不可解冲突验证诚实放行、以及 5 个局部修改场景）
  - `eval/run_l1_eval.py`：提供可导入异步函数 `async def run_l1_evaluation(cases_path: Path | None = None) -> dict[str, Any]` 与 CLI 入口（输出汇总表与可选 `--output` JSON/Markdown 报告），汇总指标：`total_cases`、`feasible_cases`、`itinerary_grounded_rate`、`feasible_zero_violation_rate`、`avg_transit_saved_vs_recall_pct`、`avg_transit_saved_vs_greedy_pct`、`edit_intent_fulfillment_rate`、`edit_zero_regression_rate`、`p95_elapsed_ms`

- [ ] **Step 1: Write the failing test**

Create `backend/tests/test_l1_eval_suite.py`:
```python
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_eval_module():
    script = REPO_ROOT / "eval" / "run_l1_eval.py"
    spec = importlib.util.spec_from_file_location("run_l1_eval", script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.asyncio
async def test_l1_22_cases_meet_phase2_exit_criteria() -> None:
    mod = _load_eval_module()
    report = await mod.run_l1_evaluation(REPO_ROOT / "eval" / "l1_cases.json")
    summary = report["summary"]
    assert summary["total_cases"] >= 20
    assert summary["itinerary_grounded_rate"] == 1.0
    assert summary["feasible_zero_violation_rate"] >= 0.95
    assert summary["avg_transit_saved_vs_recall_pct"] > 0.0
    assert summary["avg_transit_saved_vs_greedy_pct"] >= 0.0
    assert summary["edit_intent_fulfillment_rate"] >= 0.95
    assert summary["edit_zero_regression_rate"] >= 0.95
    assert summary["p95_elapsed_ms"] < 500.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd d:\Code\Projects\PyProjects\trip-agent\backend && .\.venv\Scripts\python.exe -m pytest tests/test_l1_eval_suite.py -v`
Expected: FAIL with `FileNotFoundError` / `AssertionError`

- [ ] **Step 3: Create `eval/l1_cases.json` and `eval/run_l1_eval.py`**

构造 22 个覆盖 6 城、多约束陷阱与 5 个局部修改场景的黄金 JSON 用例集，并编写 `eval/run_l1_eval.py` 计算全部硬指标、对比 `Recall` 与 `Greedy` 基线，并打印整洁的 Markdown 摘要表。

- [ ] **Step 4: Run full verification (pytest + ruff check + ruff format --check + CLI eval)**

Run:
```powershell
cd d:\Code\Projects\PyProjects\trip-agent\backend
.\.venv\Scripts\ruff.exe format src tests scripts ..\eval
.\.venv\Scripts\ruff.exe format --check src tests scripts ..\eval
.\.venv\Scripts\ruff.exe check src tests scripts ..\eval
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe ..\eval\run_l1_eval.py
```
Expected: 全套 pytest 全绿、ruff check & format 零错误、CLI 评测脚本输出完整 22 场景量化报表且全部达标。

- [ ] **Step 5: Commit**

```bash
git add eval/l1_cases.json eval/run_l1_eval.py backend/tests/test_l1_eval_suite.py
git commit -m "feat(eval): add 22-case L1 benchmark suite and Phase 2 exit-criteria gate test"
```
