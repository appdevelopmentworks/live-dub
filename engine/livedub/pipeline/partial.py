"""話している途中の字幕（docs/pipeline.md §4.2）。文字起こしの順番待ちもここに置く。"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class Partial:
    """話している途中の音。start_ms は先頭の時刻。"""

    start_ms: int
    audio: np.ndarray


class AsrInbox:
    """確定した区切りを先に渡す。途中の音は最新の1つだけを持ち、手が空いているときにだけ渡す。"""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._segments: deque[Any] = deque()
        self._partial: Partial | None = None
        self._closed = False
        self._busy = False

    def put(self, segment: Any) -> None:
        with self._cond:
            self._segments.append(segment)
            self._partial = None  # この音は確定したので、途中の字幕はもう要らない
            self._cond.notify()

    def offer_partial(self, partial: Partial) -> bool:
        with self._cond:
            if self._segments or self._busy or self._closed:
                return False
            self._partial = partial
            self._cond.notify()
            return True

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify()

    def has_segment(self) -> bool:
        with self._cond:
            return bool(self._segments)

    def get(self) -> tuple[str, Any] | None:
        """("segment", 区切り) か ("partial", 途中の音)。None なら全部終わった。"""
        with self._cond:
            self._busy = False
            self._cond.wait_for(lambda: self._segments or self._partial is not None or self._closed)
            if self._segments:
                self._busy = True
                return "segment", self._segments.popleft()
            if self._closed:
                return None
            partial, self._partial = self._partial, None
            self._busy = True
            return "partial", partial


class PartialTimer:
    """話し始めから決まった間隔がたったら True を返す。実際に使えたら done を呼ぶ（呼ぶまで True のまま）。"""

    def __init__(self, interval_sec: float):
        self._interval_ms = interval_sec * 1000
        self._last: float | None = None

    def due(self, speaking: bool, now_ms: float) -> bool:
        if not speaking:
            self._last = None
            return False
        if self._last is None:
            self._last = now_ms
        return now_ms - self._last >= self._interval_ms

    def done(self, now_ms: float) -> None:
        self._last = now_ms
