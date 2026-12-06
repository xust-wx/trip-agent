from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from pydantic import BaseModel, Field

from trip_agent.core.cache import SQLiteCache
from trip_agent.llm.client import LLMUsage

EventSink = Callable[[str, dict[str, Any]], Awaitable[None]]


class NodeTraceSpan(BaseModel):
    """单个图节点或并行 Worker 的耗时与状态跨度记录。"""

    node: str
    worker_id: str | None = None
    status: str
    elapsed_ms: float
    summary: str = ""


class RunTraceSummary(BaseModel):
    """单次运行的全链路可观测聚合摘要。"""

    run_id: str
    thread_id: str
    total_elapsed_ms: float
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    worker_wall_ms: float = 0.0
    worker_sum_ms: float = 0.0
    parallel_speedup: float = 1.0
    cache_hits_delta: int = 0
    cache_misses_delta: int = 0
    cache_hit_rate: float = 0.0
    map_api_calls: int = 0
    repair_rounds: int = 0
    data_sources: dict[str, Any] = Field(default_factory=dict)
    spans: list[NodeTraceSpan] = Field(default_factory=list)


def _merge_intervals_duration(intervals: list[tuple[float, float]]) -> float:
    """计算时间区间集合并集的总时长（秒），用于核算并行墙钟时间。"""
    if not intervals:
        return 0.0
    sorted_iv = sorted(intervals, key=lambda item: item[0])
    cur_start, cur_end = sorted_iv[0]
    total = 0.0
    for start, end in sorted_iv[1:]:
        if start <= cur_end:
            cur_end = max(cur_end, end)
        else:
            total += max(0.0, cur_end - cur_start)
            cur_start, cur_end = start, end
    total += max(0.0, cur_end - cur_start)
    return total


class TraceCollector:
    """采集节点/Worker 并发耗时、LLM Token、缓存增量命中率并推流事件的观测器。"""

    def __init__(
        self,
        run_id: str,
        thread_id: str,
        caches: dict[str, SQLiteCache] | None = None,
        event_sink: EventSink | None = None,
    ) -> None:
        self.run_id = run_id
        self.thread_id = thread_id
        self.caches: dict[str, SQLiteCache] = dict(caches or {})
        self.event_sink = event_sink

        self._start_ts = time.perf_counter()
        self._initial_cache_stats: dict[str, tuple[int, int]] = {
            name: (cache.stats.hits, cache.stats.misses) for name, cache in self.caches.items()
        }
        self._llm_calls = 0
        self._prompt_tokens = 0
        self._completion_tokens = 0
        self._total_tokens = 0
        self._spans: list[NodeTraceSpan] = []
        self._worker_intervals: list[tuple[float, float]] = []

    def record_llm_usage(self, usage: LLMUsage) -> None:
        """累加单次 LLM 调用次数与 Token 消耗。"""
        self._llm_calls += 1
        self._prompt_tokens += usage.prompt_tokens
        self._completion_tokens += usage.completion_tokens
        self._total_tokens += usage.total_tokens

    async def emit_event(self, event_type: str, payload: dict[str, Any]) -> None:
        """向外部事件接收器推送结构化 SSE 事件。"""
        if self.event_sink is not None:
            await self.event_sink(event_type, payload)

    @asynccontextmanager
    async def span(
        self,
        node: str,
        worker_id: str | None = None,
        summary: str = "",
    ) -> AsyncIterator[dict[str, Any]]:
        """包裹节点或 Worker 执行生命周期，自动计时、推流并记录 Span。"""
        ctx: dict[str, Any] = {"summary": summary}
        t_start = time.perf_counter()
        await self.emit_event(
            "node_update",
            {
                "run_id": self.run_id,
                "thread_id": self.thread_id,
                "node": node,
                "worker_id": worker_id,
                "status": "running",
                "summary": summary,
            },
        )
        status = "completed"
        try:
            yield ctx
        except BaseException:
            status = "failed"
            raise
        finally:
            t_end = time.perf_counter()
            elapsed_ms = round(max(0.0, (t_end - t_start) * 1000.0), 2)
            final_summary = str(ctx.get("summary", summary))
            self._spans.append(
                NodeTraceSpan(
                    node=node,
                    worker_id=worker_id,
                    status=status,
                    elapsed_ms=elapsed_ms,
                    summary=final_summary,
                )
            )
            if worker_id is not None:
                self._worker_intervals.append((t_start, t_end))
            await self.emit_event(
                "node_update",
                {
                    "run_id": self.run_id,
                    "thread_id": self.thread_id,
                    "node": node,
                    "worker_id": worker_id,
                    "status": status,
                    "elapsed_ms": elapsed_ms,
                    "summary": final_summary,
                },
            )

    def finalize(
        self,
        repair_rounds: int = 0,
        data_sources: dict[str, Any] | None = None,
    ) -> RunTraceSummary:
        """汇总本轮运行的并行加速比、缓存增量命中率与全量 Span 指标。"""
        total_elapsed_ms = round(max(0.0, (time.perf_counter() - self._start_ts) * 1000.0), 2)

        worker_sum_s = sum(max(0.0, end - start) for start, end in self._worker_intervals)
        worker_wall_s = _merge_intervals_duration(self._worker_intervals)
        worker_sum_ms = round(worker_sum_s * 1000.0, 2)
        worker_wall_ms = round(worker_wall_s * 1000.0, 2)
        parallel_speedup = (
            round(worker_sum_s / worker_wall_s, 2)
            if worker_wall_s > 0.0 and len(self._worker_intervals) > 1
            else 1.0
        )

        cache_hits_delta = 0
        cache_misses_delta = 0
        map_api_calls = 0
        for name, cache in self.caches.items():
            init_hits, init_misses = self._initial_cache_stats.get(name, (0, 0))
            hits_d = max(0, cache.stats.hits - init_hits)
            misses_d = max(0, cache.stats.misses - init_misses)
            cache_hits_delta += hits_d
            cache_misses_delta += misses_d
            if name == "map":
                map_api_calls = misses_d

        total_cache_ops = cache_hits_delta + cache_misses_delta
        cache_hit_rate = (
            round(cache_hits_delta / total_cache_ops, 4) if total_cache_ops > 0 else 0.0
        )

        return RunTraceSummary(
            run_id=self.run_id,
            thread_id=self.thread_id,
            total_elapsed_ms=total_elapsed_ms,
            llm_calls=self._llm_calls,
            prompt_tokens=self._prompt_tokens,
            completion_tokens=self._completion_tokens,
            total_tokens=self._total_tokens,
            worker_wall_ms=worker_wall_ms,
            worker_sum_ms=worker_sum_ms,
            parallel_speedup=parallel_speedup,
            cache_hits_delta=cache_hits_delta,
            cache_misses_delta=cache_misses_delta,
            cache_hit_rate=cache_hit_rate,
            map_api_calls=map_api_calls,
            repair_rounds=repair_rounds,
            data_sources=dict(data_sources or {}),
            spans=list(self._spans),
        )
