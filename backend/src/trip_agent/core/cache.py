from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiosqlite


@dataclass
class CacheStats:
    hits: int = 0
    misses: int = 0

    @property
    def total(self) -> int:
        return self.hits + self.misses

    @property
    def hit_rate(self) -> float:
        return (self.hits / self.total) if self.total > 0 else 0.0


class SQLiteCache:
    """轻量级异步 SQLite TTL 缓存，用于缓存高德 MCP 地理与路网查询结果。"""

    def __init__(self, db_path: str | Path, default_ttl: int = 86400) -> None:
        self.db_path = Path(db_path)
        self.default_ttl = default_ttl
        self.stats = CacheStats()
        self._initialized = False

    async def initialize(self) -> None:
        if self._initialized:
            return
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS kv_cache (
                    cache_key TEXT PRIMARY KEY,
                    namespace TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_kv_cache_expires ON kv_cache(expires_at)"
            )
            await db.commit()
        self._initialized = True

    @staticmethod
    def make_key(namespace: str, payload: dict[str, Any]) -> str:
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        digest = hashlib.sha256(f"{namespace}:{raw}".encode()).hexdigest()
        return f"{namespace}:{digest}"

    async def get(self, namespace: str, payload: dict[str, Any]) -> Any | None:
        await self.initialize()
        key = self.make_key(namespace, payload)
        now = time.time()
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT value_json, expires_at FROM kv_cache WHERE cache_key = ?",
                (key,),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                self.stats.misses += 1
                return None
            value_json, expires_at = row
            if expires_at < now:
                await db.execute("DELETE FROM kv_cache WHERE cache_key = ?", (key,))
                await db.commit()
                self.stats.misses += 1
                return None
        self.stats.hits += 1
        return json.loads(value_json)

    async def set(
        self,
        namespace: str,
        payload: dict[str, Any],
        value: Any,
        ttl: int | None = None,
    ) -> None:
        await self.initialize()
        ttl_sec = self.default_ttl if ttl is None else ttl
        if ttl_sec <= 0:
            return
        key = self.make_key(namespace, payload)
        now = time.time()
        expires_at = now + ttl_sec
        serialized = json.dumps(value, ensure_ascii=False)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO kv_cache (cache_key, namespace, value_json, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    value_json = excluded.value_json,
                    expires_at = excluded.expires_at,
                    created_at = excluded.created_at
                """,
                (key, namespace, serialized, expires_at, now),
            )
            await db.commit()

    async def clear_expired(self) -> int:
        await self.initialize()
        now = time.time()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("DELETE FROM kv_cache WHERE expires_at < ?", (now,))
            await db.commit()
            return cursor.rowcount
