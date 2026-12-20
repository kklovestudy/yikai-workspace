"""进程内事件总线 → SSE（技术设计 7、8）：任务进度、日志行、数据集更新通知。

任务在工作线程里跑，publish() 可以从任意线程调用；每个 SSE 连接是一个订阅者，
有自己的 asyncio 队列，通过 call_soon_threadsafe 投递。订阅者读得太慢、队列满了，
就给它发一个 resync 事件并丢弃积压，前端收到后整体重取一次，不会无限占内存。
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import threading
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

QUEUE_MAX = 1000


@dataclass
class Event:
    id: int
    type: str  # run / log / dataset / resync / ready
    data: dict[str, Any]

    def sse(self) -> str:
        body = json.dumps(self.data, ensure_ascii=False, separators=(",", ":"))
        return f"id: {self.id}\nevent: {self.type}\ndata: {body}\n\n"


@dataclass(eq=False)
class Subscriber:
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(QUEUE_MAX))
    overflowed: bool = False

    def _put(self, ev: Event | None) -> None:
        if ev is None:
            self._drain()
            self.queue.put_nowait(None)
            return
        if self.overflowed:
            return
        try:
            self.queue.put_nowait(ev)
        except asyncio.QueueFull:
            self._drain()
            self.overflowed = True
            self.queue.put_nowait(Event(ev.id, "resync", {"reason": "事件积压，已丢弃"}))

    def _drain(self) -> None:
        while not self.queue.empty():
            self.queue.get_nowait()

    async def get(self) -> Event | None:
        ev = await self.queue.get()
        if ev is not None and ev.type == "resync":
            self.overflowed = False
        return ev


class EventBus:
    def __init__(self) -> None:
        self._subs: set[Subscriber] = set()
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self.closed = False

    def subscribe(self) -> Subscriber:
        sub = Subscriber(asyncio.get_running_loop())
        with self._lock:
            self._subs.add(sub)
            if self.closed:
                sub.queue.put_nowait(None)
        return sub

    def unsubscribe(self, sub: Subscriber) -> None:
        with self._lock:
            self._subs.discard(sub)

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subs)

    def publish(self, type_: str, data: dict[str, Any]) -> None:
        ev = Event(next(self._ids), type_, data)
        self._deliver(ev)

    def close(self) -> None:
        """停机时调用：让所有 SSE 连接结束，uvicorn 不用等连接超时。"""
        self.closed = True
        self._deliver(None)

    def _deliver(self, ev: Event | None) -> None:
        with self._lock:
            subs = list(self._subs)
        for s in subs:
            try:
                s.loop.call_soon_threadsafe(s._put, ev)
            except RuntimeError:  # 事件循环已关闭
                self.unsubscribe(s)
