from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx


class _AsyncChunkStream(httpx.AsyncByteStream):
    """基于异步队列逐块输出 ASGI 响应体，并在关闭时通知上游连接断开。"""

    def __init__(
        self,
        chunks: asyncio.Queue[bytes | BaseException | None],
        on_close: Callable[[], Awaitable[None]],
    ) -> None:
        self._chunks = chunks
        self._on_close = on_close
        self._closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        while True:
            item = await self._chunks.get()
            if item is None:
                break
            if isinstance(item, BaseException):
                raise item
            if item:
                yield item

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._on_close()


class StreamingASGITransport(httpx.AsyncBaseTransport):
    """支持真实增量流式分块与客户端主动断开信号的测试用 ASGI Transport。"""

    def __init__(
        self,
        app: Any,
        *,
        client: tuple[str, int] = ("127.0.0.1", 123),
        server: tuple[str, int] | None = None,
        close_timeout: float = 2.0,
    ) -> None:
        self.app = app
        self.client = client
        self.server = server
        self.close_timeout = close_timeout

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        url = request.url
        raw_path = url.raw_path.split(b"?", 1)[0]
        scheme = url.scheme or "http"
        host = url.host or "test"
        port = url.port or (443 if scheme == "https" else 80)

        scope: dict[str, Any] = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": request.method,
            "scheme": scheme,
            "path": url.path,
            "raw_path": raw_path,
            "query_string": url.query,
            "root_path": "",
            "headers": [(k.lower(), v) for k, v in request.headers.raw],
            "client": self.client,
            "server": self.server or (host, port),
        }

        disconnected = asyncio.Event()
        request_sent = False

        async def receive() -> dict[str, Any]:
            nonlocal request_sent
            if not request_sent:
                request_sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await disconnected.wait()
            return {"type": "http.disconnect"}

        started = asyncio.Event()
        response_started = False
        response_finished = False
        status_code = 500
        resp_headers: list[tuple[bytes, bytes]] = []
        chunks: asyncio.Queue[bytes | BaseException | None] = asyncio.Queue()

        async def send(message: dict[str, Any]) -> None:
            nonlocal response_started, response_finished, status_code, resp_headers
            msg_type = message["type"]
            if msg_type == "http.response.start":
                status_code = int(message["status"])
                resp_headers = list(message.get("headers", []))
                response_started = True
                started.set()
            elif msg_type == "http.response.body":
                chunk = bytes(message.get("body", b""))
                if chunk:
                    chunks.put_nowait(chunk)
                if not message.get("more_body", False):
                    response_finished = True
                    chunks.put_nowait(None)

        asgi_task = asyncio.create_task(self.app(scope, receive, send))

        def _on_task_done(task: asyncio.Task[Any]) -> None:
            if not task.cancelled():
                exc = task.exception()
                if exc is not None:
                    if response_started and not response_finished:
                        chunks.put_nowait(exc)
                    started.set()
                    return
            if response_started and not response_finished:
                chunks.put_nowait(None)
            started.set()

        asgi_task.add_done_callback(_on_task_done)

        await started.wait()
        if not response_started:
            if asgi_task.done() and not asgi_task.cancelled():
                exc = asgi_task.exception()
                if exc is not None:
                    raise exc
            raise RuntimeError("ASGI application exited before sending http.response.start")

        async def _on_close() -> None:
            disconnected.set()
            if asgi_task.done():
                if not asgi_task.cancelled():
                    _ = asgi_task.exception()
                return
            try:
                await asyncio.wait_for(asyncio.shield(asgi_task), timeout=self.close_timeout)
            except TimeoutError:
                asgi_task.cancel()
                await asyncio.gather(asgi_task, return_exceptions=True)

        return httpx.Response(
            status_code=status_code,
            headers=resp_headers,
            stream=_AsyncChunkStream(chunks, on_close=_on_close),
        )


def _decode_sse_frame(
    event_id: str | None,
    event_name: str | None,
    data_lines: list[str],
) -> dict[str, Any]:
    raw_data = "\n".join(data_lines)
    return {
        "id": event_id,
        "event": event_name,
        "data": json.loads(raw_data) if raw_data else {},
    }


async def iter_sse_frames(response: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    """逐行解析 httpx 流式响应中的 SSE 事件帧，自动跳过注释行。"""
    event_id: str | None = None
    event_name: str | None = None
    data_lines: list[str] = []

    async for line in response.aiter_lines():
        if line == "":
            if event_name is not None or data_lines:
                yield _decode_sse_frame(event_id, event_name, data_lines)
                event_id = None
                event_name = None
                data_lines = []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("id: "):
            event_id = line[4:]
        elif line.startswith("event: "):
            event_name = line[7:]
        elif line.startswith("data: "):
            data_lines.append(line[6:])

    if event_name is not None or data_lines:
        yield _decode_sse_frame(event_id, event_name, data_lines)
