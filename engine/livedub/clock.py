"""セッションの時計。始めた時刻を 0 とするミリ秒（単調時計）。"""

from __future__ import annotations

import time


class Clock:
    """scale を大きくすると速く進む（テストで長い流れを短く確かめるため）。"""

    def __init__(self, scale: float = 1.0):
        self._scale = scale
        self.reset()

    def reset(self) -> None:
        self._zero = time.perf_counter()

    def now_ms(self) -> float:
        return self.at_ms(time.perf_counter())

    def at_ms(self, perf_sec: float) -> float:
        """time.perf_counter() の値を、この時計の時刻に直す。"""
        return (perf_sec - self._zero) * 1000 * self._scale

    def real(self, seconds: float) -> float:
        """この時計での秒数を、実際に待つ秒数に直す。"""
        return max(0.0, seconds) / self._scale

    def sleep(self, seconds: float) -> None:
        time.sleep(self.real(seconds))
