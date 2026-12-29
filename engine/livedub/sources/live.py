"""再生中のアプリの音（Rust が録って /ws/audio で送ってくるもの）。"""

from __future__ import annotations

import os
import queue
import threading
from collections.abc import Callable, Iterator
from typing import Any

import numpy as np

from ..clock import Clock
from .file import SAMPLE_RATE

HEADER = np.dtype([("time_us", "<u8"), ("gain", "<f4")])  # apps/desktop の capture/mod.rs の encode と同じ並び

STALLED = "取り込みが止まっています。つなぎ直しています"
SILENT = "取り込み元から音が出ていません"


def decode(message: bytes) -> tuple[int, np.ndarray]:
    """(録った時刻, 音)。時刻は engine の単調時計のマイクロ秒。"""
    head = np.frombuffer(message, HEADER, count=1)[0]
    return int(head["time_us"]), np.frombuffer(message, "<f4", offset=HEADER.itemsize)


class LiveSource:
    """録った時刻と、流した音の長さがずれたら合わせる。音の位置から計算する時刻が、実際の時刻と合い続けるように。"""

    def __init__(self, kind: str, name: str, capture: dict[str, Any], notify: Callable[[bool, str], None]):
        self.kind, self.name = kind, name
        self._cfg, self._notify = capture, notify
        self._queue: queue.Queue[tuple[int, np.ndarray] | None] = queue.Queue()
        self._running = False
        self._stop = threading.Event()
        self._attached = threading.Lock()
        self._trouble = ""

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def attach(self) -> bool:
        """音を送る相手は1つだけ。もういれば False。"""
        return not self.stopped and self._attached.acquire(blocking=False)

    def hello(self) -> dict[str, Any]:
        """Rust に最初に送る設定。engine_pid は、読み上げの音を取り込みから除くために使う。"""
        return {k: self._cfg[k] for k in ("frame_ms", "stall_after_sec")} | {"engine_pid": os.getpid()}

    def feed(self, time_us: int, samples: np.ndarray) -> None:
        if self._running:  # モデルの準備が終わるまでの音は使わない
            self._queue.put((time_us, samples))

    def stop(self) -> None:
        self._stop.set()
        self._queue.put(None)

    def _report(self, trouble: str) -> None:
        if trouble != self._trouble:
            self._trouble = trouble
            self._notify(not trouble, trouble)

    def frames(self, clock: Clock) -> Iterator[np.ndarray]:
        self._running = True
        sent = 0  # 流したサンプル数。時計の sent / 16000 秒まで流したことになる
        silent = 0
        slack = SAMPLE_RATE * self._cfg["resync_ms"] // 1000
        while not self.stopped:
            try:
                item = self._queue.get(timeout=clock.real(self._cfg["stall_after_sec"]))
            except queue.Empty:
                self._report(STALLED)
                continue
            if item is None:
                return
            time_us, samples = item
            silent = 0 if samples.any() else silent + len(samples)
            self._report(SILENT if silent >= self._cfg["silent_after_sec"] * SAMPLE_RATE else "")
            ahead = round(clock.at_ms(time_us / 1e6) * SAMPLE_RATE / 1000) - sent
            if ahead > slack or (sent == 0 and ahead > 0):
                yield np.zeros(ahead, np.float32)
                sent += ahead
            elif ahead < -slack or (sent == 0 and ahead < 0):
                samples = samples[-ahead:]
            if len(samples):
                yield samples
                sent += len(samples)
