"""轻量内存滑窗速率限制与每日 Token / 地图 API 配额守卫。"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Sequence

from trip_agent.tools.date_parser import shanghai_today


class RateLimitExceededError(RuntimeError):
    """触发按 IP / X-User-Id 的 60 秒滑窗速率限制。"""

    def __init__(self, message: str, *, retry_after_seconds: int = 1) -> None:
        super().__init__(message)
        self.retry_after_seconds = max(1, int(retry_after_seconds))


class DailyQuotaExceededError(RuntimeError):
    """触发每日 LLM Token 或高德地图 API 调用配额上限。"""


class SlidingWindowRateLimiter:
    """按 client_key 维护 60 秒滑窗请求时间戳，内置 LRU 键上限防内存膨胀。"""

    def __init__(
        self,
        *,
        enabled: bool = True,
        max_requests_per_minute: int = 60,
        window_seconds: float = 60.0,
        max_keys: int = 4096,
    ) -> None:
        self.enabled = bool(enabled)
        self.max_requests_per_minute = max(1, int(max_requests_per_minute))
        self.window_seconds = max(1.0, float(window_seconds))
        self.max_keys = max(16, int(max_keys))
        self._buckets: dict[str, deque[float]] = {}

    def _prune_old_keys(self, now: float) -> None:
        cutoff = now - self.window_seconds
        expired = [k for k, q in self._buckets.items() if not q or q[-1] <= cutoff]
        for k in expired:
            self._buckets.pop(k, None)
        while len(self._buckets) >= self.max_keys:
            oldest_key = min(
                self._buckets,
                key=lambda k: self._buckets[k][-1] if self._buckets[k] else 0.0,
            )
            self._buckets.pop(oldest_key, None)

    def check_and_record(self, key: str) -> None:
        """校验是否允许请求并记录时间戳；超限抛出 RateLimitExceededError。"""
        self.check_and_record_many((key,))

    def check_and_record_many(self, keys: Sequence[str]) -> None:
        """原子两阶段校验多桶限流（如 ip:* 与 uid:*）：任一超限均不创建新桶也不写入时间戳。"""
        if not self.enabled:
            return
        unique_keys = list(dict.fromkeys(str(k) for k in keys if str(k)))
        if not unique_keys:
            return
        now = time.monotonic()
        cutoff = now - self.window_seconds
        max_retry_after = 0
        exceeded = False

        # 第一阶段：只读检查已存在桶，绝不提前创建缺失 key
        for key in unique_keys:
            bucket = self._buckets.get(key)
            if bucket is None:
                continue
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests_per_minute:
                retry_after = math.ceil(self.window_seconds - (now - bucket[0]))
                max_retry_after = max(max_retry_after, retry_after)
                exceeded = True

        if exceeded:
            raise RateLimitExceededError(
                f"请求过于频繁（上限 {self.max_requests_per_minute} 次/分钟），请稍后重试。",
                retry_after_seconds=max(1, max_retry_after),
            )

        # 第二阶段：全部通过后再按需建桶并写入时间戳
        for key in unique_keys:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self.max_keys:
                    self._prune_old_keys(now)
                bucket = deque()
                self._buckets[key] = bucket
            bucket.append(now)


class DailyQuotaGuard:
    """按上海自然日累计 LLM Token 与高德地图 API 调用次数，0 表示不设上限。"""

    def __init__(
        self,
        *,
        daily_token_budget: int = 0,
        daily_map_api_budget: int = 0,
    ) -> None:
        self.daily_token_budget = max(0, int(daily_token_budget))
        self.daily_map_api_budget = max(0, int(daily_map_api_budget))
        self._day_key: str = shanghai_today().isoformat()
        self._tokens_used: int = 0
        self._map_calls_used: int = 0

    def _roll_day_if_needed(self) -> None:
        today = shanghai_today().isoformat()
        if today != self._day_key:
            self._day_key = today
            self._tokens_used = 0
            self._map_calls_used = 0

    def check_allowed(self) -> None:
        """在启动规划任务前校验当日剩余配额。"""
        self._roll_day_if_needed()
        if self.daily_token_budget > 0 and self._tokens_used >= self.daily_token_budget:
            raise DailyQuotaExceededError(
                f"今日 LLM Token 配额已达上限（{self.daily_token_budget}），请明日再试。"
            )
        if self.daily_map_api_budget > 0 and self._map_calls_used >= self.daily_map_api_budget:
            raise DailyQuotaExceededError(
                f"今日地图 API 调用配额已达上限（{self.daily_map_api_budget}），请明日再试。"
            )

    def record_usage(self, *, tokens: int = 0, map_calls: int = 0) -> None:
        """在单次运行完成后累加实际消耗。"""
        self._roll_day_if_needed()
        if tokens > 0:
            self._tokens_used += int(tokens)
        if map_calls > 0:
            self._map_calls_used += int(map_calls)

    @property
    def usage_snapshot(self) -> dict[str, int | str]:
        self._roll_day_if_needed()
        return {
            "day": self._day_key,
            "tokens_used": self._tokens_used,
            "map_calls_used": self._map_calls_used,
            "daily_token_budget": self.daily_token_budget,
            "daily_map_api_budget": self.daily_map_api_budget,
        }
