"""音声・動画のファイルを、実時間の速さで流す。"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path

import numpy as np

from ..clock import Clock
from ..engines.base import EngineError

SAMPLE_RATE = 16000


def read_audio(path: Path) -> np.ndarray:
    """16kHz・モノラル・float32 にして全部読む（PyAV が ffmpeg の部品を含むので、ffmpeg は要らない）。"""
    from av.error import FFmpegError
    from faster_whisper import decode_audio

    if not path.is_file():
        raise EngineError(f"ファイルがありません: {path}")
    try:
        return decode_audio(str(path), sampling_rate=SAMPLE_RATE)
    except (FFmpegError, IndexError) as e:
        raise EngineError(f"音声を読めないファイルです: {path}") from e


class FileSource:
    kind = "file"

    def __init__(self, audio: np.ndarray, name: str, frame_ms: int):
        self.name = name
        self._audio = audio
        self._size = SAMPLE_RATE * frame_ms // 1000
        self._stop = threading.Event()

    def frames(self, clock: Clock) -> Iterator[np.ndarray]:
        """音の n サンプル目が、時計の n / 16000 秒に「話し終わった」ように届ける。"""
        for start in range(0, len(self._audio), self._size):
            chunk = self._audio[start:start + self._size]
            due_ms = (start + len(chunk)) * 1000 / SAMPLE_RATE
            if self._stop.wait(clock.real((due_ms - clock.now_ms()) / 1000)):
                return
            yield chunk

    def stop(self) -> None:
        self._stop.set()
