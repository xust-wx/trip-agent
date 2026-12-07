from __future__ import annotations

import json
import time
from typing import Any

from trip_agent.storage import RunEventRecord


def format_sse_event(record: RunEventRecord) -> str:
    """将持久化的 RunEventRecord 序列化为标准 SSE 帧（含 id/event/data）。"""
    payload_data: dict[str, Any] = {
        **record.payload,
        "seq": record.seq,
        "type": record.event_type,
        "run_id": record.run_id,
        "thread_id": record.thread_id,
    }
    encoded = json.dumps(payload_data, ensure_ascii=False)
    return f"id: {record.seq}\nevent: {record.event_type}\ndata: {encoded}\n\n"


def format_heartbeat_event(run_id: str, thread_id: str) -> str:
    """生成不落库的 SSE 保活心跳帧（seq=null）。"""
    payload_data: dict[str, Any] = {
        "type": "heartbeat",
        "seq": None,
        "run_id": run_id,
        "thread_id": thread_id,
        "ts": time.time(),
    }
    encoded = json.dumps(payload_data, ensure_ascii=False)
    return f"event: heartbeat\ndata: {encoded}\n\n"
