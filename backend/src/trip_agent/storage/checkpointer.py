from __future__ import annotations

from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from pydantic import BaseModel

from trip_agent.schemas import models as schema_models
from trip_agent.storage.app_db import AppDatabase


def _discover_schema_models(module: Any) -> list[tuple[str, str]]:
    """收集模块中定义的所有 Pydantic BaseModel 子类全限定名元组。"""
    discovered: list[tuple[str, str]] = []
    for obj in vars(module).values():
        if (
            isinstance(obj, type)
            and issubclass(obj, BaseModel)
            and obj is not BaseModel
            and obj.__module__ == module.__name__
        ):
            discovered.append((obj.__module__, obj.__name__))
    return discovered


def build_checkpoint_serializer(
    extra_models: Iterable[tuple[str, str]] = (),
) -> JsonPlusSerializer:
    """构造挂载完整 schema 模型白名单的严格 msgpack 序列化器。"""
    allowlist = sorted(set(_discover_schema_models(schema_models)) | set(extra_models))
    return JsonPlusSerializer(allowed_msgpack_modules=allowlist)


@asynccontextmanager
async def open_sqlite_checkpointer(
    db_path: str | Path,
    extra_models: Iterable[tuple[str, str]] = (),
) -> AsyncIterator[AsyncSqliteSaver]:
    """打开并初始化带严格 msgpack 白名单的 AsyncSqliteSaver 上下文。"""
    path_str = str(db_path)
    if path_str != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = await aiosqlite.connect(path_str, timeout=30.0)
    try:
        if path_str != ":memory:":
            await conn.execute("PRAGMA journal_mode=WAL")
            await conn.execute("PRAGMA busy_timeout=10000")
        saver = AsyncSqliteSaver(
            conn,
            serde=build_checkpoint_serializer(extra_models),
        )
        await saver.setup()
        yield saver
    finally:
        await conn.close()


async def delete_trip_everywhere(
    app_db: AppDatabase,
    checkpointer: AsyncSqliteSaver,
    thread_id: str,
    user_id: str,
) -> None:
    """校验归属后级联清除 checkpoints.db 与 app.db 中该行程的全部数据。"""
    # 先校验归属再幂等删除 checkpoints.db，最后删除 app.db 索引记录；
    # 防止 adelete_thread 失败时 app.db 记录已消失导致无法重试清理孤儿隐私数据。
    await app_db.get_trip_for_user(thread_id, user_id)
    await checkpointer.adelete_thread(thread_id)
    await app_db.delete_trip_records(thread_id, user_id)
