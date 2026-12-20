"""事件流 GET /api/events（SSE）：任务进度、日志行、数据集更新通知。

浏览器的 EventSource 不能带自定义请求头，所以这个接口不验令牌，只做 Host 校验
（技术设计 11）；推送的只有任务状态和日志，不含数据本身。
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from workbench.api.deps import BusDep
from workbench.events import EventBus

router = APIRouter(prefix="/api")

HEARTBEAT_S = 15.0


async def _stream(request: Request, bus: EventBus, heartbeat: float = HEARTBEAT_S):
    sub = bus.subscribe()
    try:
        # retry：断线后浏览器 2 秒重连；ready 让前端知道连上了，并整体重取一次
        yield "retry: 2000\nevent: ready\ndata: {}\n\n"
        while True:
            try:
                ev = await asyncio.wait_for(sub.get(), timeout=heartbeat)
            except TimeoutError:
                if await request.is_disconnected():
                    break
                yield ": ping\n\n"
                continue
            if ev is None:
                break
            yield ev.sse()
    finally:
        bus.unsubscribe(sub)


@router.get("/events", include_in_schema=False)
async def events(request: Request, bus: BusDep) -> StreamingResponse:
    return StreamingResponse(
        _stream(request, bus, request.app.state.sse_heartbeat),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
