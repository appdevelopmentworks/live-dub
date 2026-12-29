"""画面への知らせ（/ws/events）。パイプラインのスレッドから受け取り、つながっている画面すべてに送る。"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

QUEUE_SIZE = 1000  # 受け取らない画面のためにメモリを使い続けないための上限


class Hub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: dict[asyncio.Queue[dict[str, Any]], asyncio.AbstractEventLoop] = {}

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        """イベントループの中から呼ぶ。"""
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(QUEUE_SIZE)
        with self._lock:
            self._clients[q] = asyncio.get_running_loop()
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._clients.pop(q, None)

    def emit(self, event: dict[str, Any]) -> None:
        """どのスレッドから呼んでもよい。"""
        with self._lock:
            clients = list(self._clients.items())
        for q, loop in clients:
            try:
                loop.call_soon_threadsafe(self._put, q, event)
            except RuntimeError:  # 終了中でループが閉じている
                self.unsubscribe(q)

    @staticmethod
    def _put(q: asyncio.Queue[dict[str, Any]], event: dict[str, Any]) -> None:
        if q.full():
            q.get_nowait()  # 古いものから捨てる
        q.put_nowait(event)
