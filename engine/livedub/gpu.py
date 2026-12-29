"""GPU の情報。

Windows ではアプリごとの VRAM が取れず、Ollama の /api/ps も実際より小さく出ることがある
（muse-glimmer-1.5 で 3.3GB と表示）。使用量は GPU 全体の値の差で見る。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

import pynvml

MIB = 1024 * 1024


@dataclass(frozen=True)
class GpuInfo:
    name: str
    driver: str
    total_mib: int
    used_mib: int


def gpu_info() -> GpuInfo:
    """NVIDIA の GPU がなければ pynvml.NVMLError を投げる。"""
    pynvml.nvmlInit()
    h = pynvml.nvmlDeviceGetHandleByIndex(0)
    mem = pynvml.nvmlDeviceGetMemoryInfo(h)
    return GpuInfo(pynvml.nvmlDeviceGetName(h), pynvml.nvmlSystemGetDriverVersion(),
                   mem.total // MIB, mem.used // MIB)


class PeakVram:
    """with の間、GPU 全体の使用量を見張って最大を残す。"""

    def __init__(self, interval_sec: float):
        self._interval = interval_sec
        self._stop = threading.Event()
        self.peak_mib = 0

    def _run(self) -> None:
        while True:
            self.peak_mib = max(self.peak_mib, gpu_info().used_mib)
            if self._stop.wait(self._interval):
                return

    def __enter__(self) -> PeakVram:
        self.peak_mib = gpu_info().used_mib
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join()
