from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite
from pydantic import BaseModel, Field

from trip_agent.schemas.models import TripItinerary, TripStatus, UserPreferences


class TripStorageError(Exception):
    """持久化存储层基础异常。"""


class TripNotFoundError(TripStorageError):
    """目标行程不存在。"""


class TripAccessDeniedError(TripStorageError):
    """当前用户无权访问目标行程。"""


class RunInProgressError(TripStorageError):
    """目标行程已有运行中的任务，原子抢锁失败。"""


class TripRecord(BaseModel):
    """app.db 中 trips 表的行程索引与快照记录。"""

    thread_id: str
    parent_thread_id: str | None = None
    user_id: str
    title: str = "新行程"
    destination: str | None = None
    status: TripStatus = "waiting_hitl"
    active_run_id: str | None = None
    latest_itinerary: TripItinerary | None = None
    created_at: float
    updated_at: float


class RunEventRecord(BaseModel):
    """app.db 中 run_events 表的单条 SSE 流水记录。"""

    id: int | None = None
    run_id: str
    thread_id: str
    seq: int
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: float


class RunTraceRecord(BaseModel):
    """app.db 中 run_traces 表的单次执行观测摘要记录。"""

    run_id: str
    thread_id: str
    user_id: str
    status: str
    total_elapsed_ms: float = 0.0
    total_tokens: int = 0
    trace_payload: dict[str, Any] = Field(default_factory=dict)
    created_at: float = Field(default_factory=time.time)


class TripMessageRecord(BaseModel):
    """app.db 中 trip_messages 表的单条持久化对话消息记录。"""

    id: int | None = None
    thread_id: str
    run_id: str | None = None
    role: str
    content: str
    created_at: float = Field(default_factory=time.time)


_TRIP_SELECT_COLUMNS = """
    thread_id,
    parent_thread_id,
    user_id,
    title,
    destination,
    status,
    active_run_id,
    latest_itinerary_json,
    created_at,
    updated_at
"""


def _row_to_trip_record(row: aiosqlite.Row) -> TripRecord:
    raw_itinerary = row["latest_itinerary_json"]
    latest_itinerary = (
        TripItinerary.model_validate_json(raw_itinerary) if raw_itinerary is not None else None
    )
    return TripRecord(
        thread_id=row["thread_id"],
        parent_thread_id=row["parent_thread_id"],
        user_id=row["user_id"],
        title=row["title"],
        destination=row["destination"],
        status=row["status"],
        active_run_id=row["active_run_id"],
        latest_itinerary=latest_itinerary,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class AppDatabase:
    """管理 app.db 四表及预留 auth_accounts 表的异步 SQLite 仓储。"""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self._initialized = False
        self._init_lock = asyncio.Lock()
        self._event_write_lock = asyncio.Lock()

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[aiosqlite.Connection]:
        conn = await aiosqlite.connect(self.db_path, timeout=30.0)
        try:
            conn.row_factory = aiosqlite.Row
            await conn.execute("PRAGMA busy_timeout=10000")
            yield conn
        finally:
            await conn.close()

    async def initialize(self) -> None:
        """创建目录并初始化 WAL 模式与全部数据表及索引。"""
        if self._initialized:
            return
        async with self._init_lock:
            if self._initialized:
                return
            if str(self.db_path) != ":memory:":
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
            async with self._connect() as db:
                await db.execute("PRAGMA journal_mode=WAL")
                await db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS trips (
                        thread_id TEXT PRIMARY KEY,
                        parent_thread_id TEXT,
                        user_id TEXT NOT NULL,
                        title TEXT NOT NULL,
                        destination TEXT,
                        status TEXT NOT NULL,
                        active_run_id TEXT,
                        latest_itinerary_json TEXT,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL
                    )
                    """
                )
                await db.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_trips_user_updated
                    ON trips(user_id, updated_at DESC)
                    """
                )
                await db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS run_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        run_id TEXT NOT NULL,
                        thread_id TEXT NOT NULL,
                        seq INTEGER NOT NULL,
                        event_type TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        UNIQUE(run_id, seq)
                    )
                    """
                )
                await db.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_run_events_thread_run_seq
                    ON run_events(thread_id, run_id, seq)
                    """
                )
                await db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS user_preferences (
                        user_id TEXT PRIMARY KEY,
                        preferences_json TEXT NOT NULL,
                        updated_at REAL NOT NULL
                    )
                    """
                )
                await db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS run_traces (
                        run_id TEXT PRIMARY KEY,
                        thread_id TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        status TEXT NOT NULL,
                        total_elapsed_ms REAL NOT NULL,
                        total_tokens INTEGER NOT NULL,
                        trace_payload_json TEXT NOT NULL,
                        created_at REAL NOT NULL
                    )
                    """
                )
                await db.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_run_traces_thread_created
                    ON run_traces(thread_id, created_at DESC)
                    """
                )
                await db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS trip_messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        thread_id TEXT NOT NULL,
                        run_id TEXT,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        created_at REAL NOT NULL
                    )
                    """
                )
                await db.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_trip_messages_thread_id
                    ON trip_messages(thread_id, id)
                    """
                )
                await db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS auth_accounts (
                        provider TEXT NOT NULL,
                        external_id TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        PRIMARY KEY(provider, external_id)
                    )
                    """
                )
                await db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS trip_undo_snapshots (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        thread_id TEXT NOT NULL,
                        itinerary_json TEXT NOT NULL,
                        created_at REAL NOT NULL
                    )
                    """
                )
                await db.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_trip_undo_snapshots_thread_id
                    ON trip_undo_snapshots(thread_id, id DESC)
                    """
                )
                await db.commit()
            self._initialized = True

    async def create_trip(
        self,
        user_id: str,
        title: str = "新行程",
        destination: str | None = None,
        parent_thread_id: str | None = None,
    ) -> TripRecord:
        """服务端生成 thread_id 创建新行程记录，初始状态为 waiting_hitl。"""
        await self.initialize()
        thread_id = uuid.uuid4().hex
        now = time.time()
        async with self._connect() as db:
            await db.execute(
                """
                INSERT INTO trips (
                    thread_id,
                    parent_thread_id,
                    user_id,
                    title,
                    destination,
                    status,
                    active_run_id,
                    latest_itinerary_json,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, 'waiting_hitl', NULL, NULL, ?, ?)
                """,
                (thread_id, parent_thread_id, user_id, title, destination, now, now),
            )
            await db.commit()
        return TripRecord(
            thread_id=thread_id,
            parent_thread_id=parent_thread_id,
            user_id=user_id,
            title=title,
            destination=destination,
            status="waiting_hitl",
            active_run_id=None,
            latest_itinerary=None,
            created_at=now,
            updated_at=now,
        )

    async def get_trip_for_user(self, thread_id: str, user_id: str) -> TripRecord:
        """按 thread_id 获取行程并强制校验 user_id 归属。"""
        await self.initialize()
        async with (
            self._connect() as db,
            db.execute(
                f"SELECT {_TRIP_SELECT_COLUMNS} FROM trips WHERE thread_id = ?",
                (thread_id,),
            ) as cursor,
        ):
            row = await cursor.fetchone()
        if row is None:
            raise TripNotFoundError(f"Trip '{thread_id}' not found")
        if row["user_id"] != user_id:
            raise TripAccessDeniedError(f"User '{user_id}' does not own trip '{thread_id}'")
        return _row_to_trip_record(row)

    async def list_trips_for_user(
        self,
        user_id: str,
        limit: int = 50,
        *,
        exclude_empty_shells: bool = False,
    ) -> list[TripRecord]:
        """按更新时间倒序列出指定用户的历史行程。"""
        await self.initialize()
        shell_filter = (
            """
            AND NOT (
                status = 'completed'
                AND latest_itinerary_json IS NULL
                AND (destination IS NULL OR TRIM(destination) = '')
                AND title = '新行程'
            )
            """
            if exclude_empty_shells
            else ""
        )
        async with (
            self._connect() as db,
            db.execute(
                f"""
                SELECT {_TRIP_SELECT_COLUMNS}
                FROM trips
                WHERE user_id = ?{shell_filter}
                ORDER BY updated_at DESC, rowid DESC
                LIMIT ?
                """,
                (user_id, limit),
            ) as cursor,
        ):
            rows = await cursor.fetchall()
        return [_row_to_trip_record(row) for row in rows]

    async def acquire_run_lock(
        self,
        thread_id: str,
        user_id: str,
        run_id: str | None = None,
    ) -> str:
        """校验归属后通过 SQL 条件更新原子抢占 active_run_id 并发锁。"""
        await self.get_trip_for_user(thread_id, user_id)
        effective_run_id = run_id or uuid.uuid4().hex
        now = time.time()
        async with self._connect() as db:
            cursor = await db.execute(
                """
                UPDATE trips
                SET active_run_id = ?, status = 'planning', updated_at = ?
                WHERE thread_id = ? AND user_id = ? AND active_run_id IS NULL
                """,
                (effective_run_id, now, thread_id, user_id),
            )
            await db.commit()
            if cursor.rowcount == 0:
                raise RunInProgressError(f"Trip '{thread_id}' already has an active run")
        return effective_run_id

    async def release_run_lock(
        self,
        thread_id: str,
        run_id: str,
        final_status: TripStatus,
        title: str | None = None,
        destination: str | None = None,
        latest_itinerary: TripItinerary | None = None,
    ) -> None:
        """释放 active_run_id 锁并更新最终状态，使用 COALESCE 保留已有字段。"""
        await self.initialize()
        now = time.time()
        itinerary_json = (
            latest_itinerary.model_dump_json() if latest_itinerary is not None else None
        )
        async with self._connect() as db:
            await db.execute(
                """
                UPDATE trips
                SET active_run_id = NULL,
                    status = ?,
                    title = COALESCE(?, title),
                    destination = COALESCE(?, destination),
                    latest_itinerary_json = COALESCE(?, latest_itinerary_json),
                    updated_at = ?
                WHERE thread_id = ? AND active_run_id = ?
                """,
                (final_status, title, destination, itinerary_json, now, thread_id, run_id),
            )
            await db.commit()

    async def recover_stale_runs(self) -> int:
        """服务启动时将残留 planning 或未释放锁的行程恢复为 failed 并释放锁。"""
        await self.initialize()
        now = time.time()
        async with self._connect() as db:
            cursor = await db.execute(
                """
                UPDATE trips
                SET status = 'failed', active_run_id = NULL, updated_at = ?
                WHERE status = 'planning' OR active_run_id IS NOT NULL
                """,
                (now,),
            )
            await db.commit()
            return int(cursor.rowcount)

    async def append_run_event(
        self,
        run_id: str,
        thread_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> RunEventRecord:
        """以 BEGIN IMMEDIATE 事务追加单条运行事件，保证同一 run_id 下 seq 严格递增。"""
        await self.initialize()
        now = time.time()
        payload_json = json.dumps(payload, ensure_ascii=False)
        async with self._event_write_lock, self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                async with db.execute(
                    "SELECT COALESCE(MAX(seq), 0) + 1 FROM run_events WHERE run_id = ?",
                    (run_id,),
                ) as cursor:
                    row = await cursor.fetchone()
                    next_seq = int(row[0]) if row is not None else 1
                insert_cursor = await db.execute(
                    """
                        INSERT INTO run_events (
                            run_id,
                            thread_id,
                            seq,
                            event_type,
                            payload_json,
                            created_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                    (run_id, thread_id, next_seq, event_type, payload_json, now),
                )
                event_id = insert_cursor.lastrowid
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        return RunEventRecord(
            id=event_id,
            run_id=run_id,
            thread_id=thread_id,
            seq=next_seq,
            event_type=event_type,
            payload=dict(payload),
            created_at=now,
        )

    async def list_run_events(
        self,
        run_id: str,
        after_seq: int = 0,
        *,
        thread_id: str | None = None,
        user_id: str | None = None,
    ) -> list[RunEventRecord]:
        """按 seq 增量拉取运行事件；传入 user_id 时强制校验行程归属。"""
        await self.initialize()
        if user_id is not None:
            if thread_id is not None:
                await self.get_trip_for_user(thread_id, user_id)
            else:
                async with (
                    self._connect() as db,
                    db.execute(
                        "SELECT DISTINCT thread_id FROM run_events WHERE run_id = ?",
                        (run_id,),
                    ) as cursor,
                ):
                    tids = [r["thread_id"] for r in await cursor.fetchall()]
                for tid in tids:
                    await self.get_trip_for_user(tid, user_id)

        query = """
            SELECT id, run_id, thread_id, seq, event_type, payload_json, created_at
            FROM run_events
            WHERE run_id = ? AND seq > ?
        """
        params: list[Any] = [run_id, after_seq]
        if thread_id is not None:
            query += " AND thread_id = ?"
            params.append(thread_id)
        query += " ORDER BY seq ASC"

        async with self._connect() as db, db.execute(query, tuple(params)) as cursor:
            rows = await cursor.fetchall()
        return [
            RunEventRecord(
                id=row["id"],
                run_id=row["run_id"],
                thread_id=row["thread_id"],
                seq=row["seq"],
                event_type=row["event_type"],
                payload=json.loads(row["payload_json"]),
                created_at=row["created_at"],
            )
            for row in rows
        ]

    async def cleanup_expired_events(self, retention_seconds: int = 86400) -> int:
        """清理超过保留窗口的历史 run_events 记录。"""
        await self.initialize()
        cutoff = time.time() - retention_seconds
        async with self._connect() as db:
            cursor = await db.execute(
                "DELETE FROM run_events WHERE created_at < ?",
                (cutoff,),
            )
            await db.commit()
            return int(cursor.rowcount)

    async def get_user_preferences(self, user_id: str) -> UserPreferences:
        """读取用户长期偏好画像，未记录时返回空默认画像。"""
        await self.initialize()
        async with (
            self._connect() as db,
            db.execute(
                "SELECT preferences_json FROM user_preferences WHERE user_id = ?",
                (user_id,),
            ) as cursor,
        ):
            row = await cursor.fetchone()
        if row is None:
            return UserPreferences(user_id=user_id)
        return UserPreferences.model_validate_json(row["preferences_json"])

    async def save_user_preferences(self, prefs: UserPreferences) -> UserPreferences:
        """持久化保存或覆盖用户长期偏好画像。"""
        await self.initialize()
        now = time.time()
        prefs_json = prefs.model_dump_json()
        async with self._connect() as db:
            await db.execute(
                """
                INSERT INTO user_preferences (user_id, preferences_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    preferences_json = excluded.preferences_json,
                    updated_at = excluded.updated_at
                """,
                (prefs.user_id, prefs_json, now),
            )
            await db.commit()
        return prefs

    async def delete_user_preferences(self, user_id: str) -> None:
        """删除指定用户的长期偏好画像。"""
        await self.initialize()
        async with self._connect() as db:
            await db.execute("DELETE FROM user_preferences WHERE user_id = ?", (user_id,))
            await db.commit()

    async def save_run_trace(self, trace: RunTraceRecord) -> None:
        """写入或更新单次运行的 Trace 摘要。"""
        await self.initialize()
        payload_json = json.dumps(trace.trace_payload, ensure_ascii=False)
        async with self._connect() as db:
            await db.execute(
                """
                INSERT INTO run_traces (
                    run_id,
                    thread_id,
                    user_id,
                    status,
                    total_elapsed_ms,
                    total_tokens,
                    trace_payload_json,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    status = excluded.status,
                    total_elapsed_ms = excluded.total_elapsed_ms,
                    total_tokens = excluded.total_tokens,
                    trace_payload_json = excluded.trace_payload_json
                """,
                (
                    trace.run_id,
                    trace.thread_id,
                    trace.user_id,
                    trace.status,
                    trace.total_elapsed_ms,
                    trace.total_tokens,
                    payload_json,
                    trace.created_at,
                ),
            )
            await db.commit()

    async def list_run_traces(self, thread_id: str, user_id: str) -> list[RunTraceRecord]:
        """校验行程归属后按创建时间倒序查询该行程的所有 Trace 记录。"""
        await self.get_trip_for_user(thread_id, user_id)
        async with (
            self._connect() as db,
            db.execute(
                """
                SELECT
                    run_id,
                    thread_id,
                    user_id,
                    status,
                    total_elapsed_ms,
                    total_tokens,
                    trace_payload_json,
                    created_at
                FROM run_traces
                WHERE thread_id = ?
                ORDER BY created_at DESC, rowid DESC
                """,
                (thread_id,),
            ) as cursor,
        ):
            rows = await cursor.fetchall()
        return [
            RunTraceRecord(
                run_id=row["run_id"],
                thread_id=row["thread_id"],
                user_id=row["user_id"],
                status=row["status"],
                total_elapsed_ms=row["total_elapsed_ms"],
                total_tokens=row["total_tokens"],
                trace_payload=json.loads(row["trace_payload_json"]),
                created_at=row["created_at"],
            )
            for row in rows
        ]

    async def update_trip_itinerary_snapshot(
        self,
        thread_id: str,
        user_id: str,
        latest_itinerary: TripItinerary,
    ) -> TripRecord:
        """校验归属并在无活动运行锁时持久化更新行程快照。"""
        await self.get_trip_for_user(thread_id, user_id)
        now = time.time()
        itinerary_json = latest_itinerary.model_dump_json()
        async with self._connect() as db:
            cursor = await db.execute(
                """
                UPDATE trips
                SET latest_itinerary_json = ?, updated_at = ?
                WHERE thread_id = ? AND user_id = ? AND active_run_id IS NULL
                """,
                (itinerary_json, now, thread_id, user_id),
            )
            await db.commit()
            if cursor.rowcount == 0:
                raise RunInProgressError(f"Trip '{thread_id}' already has an active run")
        return await self.get_trip_for_user(thread_id, user_id)

    async def get_latest_run_id(self, thread_id: str, user_id: str) -> str | None:
        """校验归属后返回当前活动 run_id，否则返回最近一次事件或 Trace 的 run_id。"""
        trip = await self.get_trip_for_user(thread_id, user_id)
        if trip.active_run_id is not None:
            return trip.active_run_id

        async with self._connect() as db:
            async with db.execute(
                """
                SELECT run_id, created_at
                FROM run_events
                WHERE thread_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """,
                (thread_id,),
            ) as cursor:
                event_row = await cursor.fetchone()

            async with db.execute(
                """
                SELECT run_id, created_at
                FROM run_traces
                WHERE thread_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT 1
                """,
                (thread_id,),
            ) as cursor:
                trace_row = await cursor.fetchone()

        if event_row is not None and trace_row is not None:
            return (
                str(event_row["run_id"])
                if event_row["created_at"] >= trace_row["created_at"]
                else str(trace_row["run_id"])
            )
        if event_row is not None:
            return str(event_row["run_id"])
        if trace_row is not None:
            return str(trace_row["run_id"])
        return None

    async def has_run_for_thread(self, thread_id: str, run_id: str, user_id: str) -> bool:
        """校验归属后判断指定 run_id 是否属于该行程。"""
        trip = await self.get_trip_for_user(thread_id, user_id)
        if trip.active_run_id == run_id:
            return True

        async with self._connect() as db:
            async with db.execute(
                "SELECT 1 FROM run_events WHERE thread_id = ? AND run_id = ? LIMIT 1",
                (thread_id, run_id),
            ) as cursor:
                if await cursor.fetchone() is not None:
                    return True
            async with db.execute(
                "SELECT 1 FROM run_traces WHERE thread_id = ? AND run_id = ? LIMIT 1",
                (thread_id, run_id),
            ) as cursor:
                return await cursor.fetchone() is not None

    async def append_trip_message(
        self,
        thread_id: str,
        role: str,
        content: str,
        *,
        run_id: str | None = None,
    ) -> TripMessageRecord:
        """按时序持久化一条行程对话消息（支持 user/assistant/system 全路由记录）。"""
        await self.initialize()
        clean = content.strip()
        now = time.time()
        async with self._connect() as db:
            cursor = await db.execute(
                """
                INSERT INTO trip_messages (thread_id, run_id, role, content, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (thread_id, run_id, role, clean, now),
            )
            await db.commit()
            msg_id = int(cursor.lastrowid or 0)
        return TripMessageRecord(
            id=msg_id,
            thread_id=thread_id,
            run_id=run_id,
            role=role,
            content=clean,
            created_at=now,
        )

    async def list_trip_messages(
        self,
        thread_id: str,
        user_id: str,
    ) -> list[TripMessageRecord]:
        """校验归属后按写入顺序查询指定行程的完整对话历史。"""
        await self.get_trip_for_user(thread_id, user_id)
        async with (
            self._connect() as db,
            db.execute(
                """
                SELECT id, thread_id, run_id, role, content, created_at
                FROM trip_messages
                WHERE thread_id = ?
                ORDER BY id ASC
                """,
                (thread_id,),
            ) as cursor,
        ):
            rows = await cursor.fetchall()
        return [
            TripMessageRecord(
                id=row["id"],
                thread_id=row["thread_id"],
                run_id=row["run_id"],
                role=row["role"],
                content=row["content"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    async def push_undo_snapshot(
        self,
        thread_id: str,
        itinerary: TripItinerary,
        *,
        max_depth: int = 10,
    ) -> int:
        """将旧版可信行程快照压入服务端撤销栈并裁剪超出深度上限的记录，返回当前深度。"""
        limit = max(1, int(max_depth))
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    """
                    INSERT INTO trip_undo_snapshots(thread_id, itinerary_json, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (thread_id, itinerary.model_dump_json(), time.time()),
                )
                await db.execute(
                    """
                    DELETE FROM trip_undo_snapshots
                    WHERE thread_id = ?
                      AND id NOT IN (
                          SELECT id FROM trip_undo_snapshots
                          WHERE thread_id = ?
                          ORDER BY id DESC
                          LIMIT ?
                      )
                    """,
                    (thread_id, thread_id, limit),
                )
                async with db.execute(
                    "SELECT COUNT(*) AS cnt FROM trip_undo_snapshots WHERE thread_id = ?",
                    (thread_id,),
                ) as cursor:
                    row = await cursor.fetchone()
                await db.commit()
                return int(row["cnt"]) if row is not None else 0
            except Exception:
                await db.rollback()
                raise

    async def pop_undo_snapshot(
        self,
        thread_id: str,
    ) -> tuple[TripItinerary | None, int]:
        """在单事务内原子弹出最新撤销快照，返回 (itinerary_or_none, remaining_count)。"""
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                async with db.execute(
                    """
                    SELECT id, itinerary_json
                    FROM trip_undo_snapshots
                    WHERE thread_id = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (thread_id,),
                ) as cursor:
                    row = await cursor.fetchone()
                if row is None:
                    await db.commit()
                    return None, 0
                snap_id = int(row["id"])
                itinerary = TripItinerary.model_validate_json(row["itinerary_json"])
                await db.execute("DELETE FROM trip_undo_snapshots WHERE id = ?", (snap_id,))
                async with db.execute(
                    "SELECT COUNT(*) AS cnt FROM trip_undo_snapshots WHERE thread_id = ?",
                    (thread_id,),
                ) as cursor:
                    cnt_row = await cursor.fetchone()
                await db.commit()
                remaining = int(cnt_row["cnt"]) if cnt_row is not None else 0
                return itinerary, remaining
            except Exception:
                await db.rollback()
                raise

    async def count_undo_snapshots(self, thread_id: str) -> int:
        """查询指定行程当前可用的服务端撤销快照数量。"""
        async with (
            self._connect() as db,
            db.execute(
                "SELECT COUNT(*) AS cnt FROM trip_undo_snapshots WHERE thread_id = ?",
                (thread_id,),
            ) as cursor,
        ):
            row = await cursor.fetchone()
        return int(row["cnt"]) if row is not None else 0

    async def delete_trip_records(self, thread_id: str, user_id: str) -> None:
        """校验归属后在单事务内清除 app.db 中该行程关联的所有记录。"""
        await self.get_trip_for_user(thread_id, user_id)
        async with self._connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    "DELETE FROM trip_undo_snapshots WHERE thread_id = ?",
                    (thread_id,),
                )
                await db.execute("DELETE FROM trip_messages WHERE thread_id = ?", (thread_id,))
                await db.execute("DELETE FROM run_events WHERE thread_id = ?", (thread_id,))
                await db.execute("DELETE FROM run_traces WHERE thread_id = ?", (thread_id,))
                await db.execute(
                    "DELETE FROM trips WHERE thread_id = ? AND user_id = ?",
                    (thread_id, user_id),
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise
