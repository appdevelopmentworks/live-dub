"""声の確率から音を区切る（docs/pipeline.md §3）。純粋な処理だけで、時計もスレッドも使わない。"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

import numpy as np

SAMPLE_RATE = 16000
FRAME_SAMPLES = 512  # silero-vad が受け取る大きさ
FRAME_MS = FRAME_SAMPLES * 1000 // SAMPLE_RATE  # 32ms


@dataclass(frozen=True)
class Segment:
    audio: np.ndarray
    start_ms: int  # 余白を含む
    end_ms: int  # 余白を含む
    speech_end_ms: int  # 最後に声が聞こえた時刻。遅れはここから測る
    cut_reason: str  # silence | max_len | flush | sentence | clause


@dataclass
class _Frame:
    index: int
    audio: np.ndarray
    prob: float


class Segmenter:
    def __init__(self, vad: dict[str, Any]):
        def frames(ms: float) -> int:
            return max(1, round(ms / FRAME_MS))

        self._threshold = vad["threshold"]
        self._start = frames(vad["speech_start_ms"])
        self._silence = frames(vad["silence_end_ms"])
        self._pad = round(vad["pad_ms"] / FRAME_MS)
        self._min = frames(vad["min_segment_ms"])
        self._max = frames(vad["max_segment_sec"] * 1000)
        self._search = min(frames(vad["force_cut_search_sec"] * 1000), self._max - 1)
        self._early = frames(vad["early_cut_search_ms"])
        self._index = 0
        self._before: deque[_Frame] = deque(maxlen=self._pad + self._start)  # 話し始める前の音
        self._frames: list[_Frame] = []  # 話している区間（空なら話していない）
        self._first_voice = 0
        self._last_voice = 0
        self._continued = False  # 強制で区切った続きか

    @property
    def speaking(self) -> bool:
        return bool(self._frames)

    def current(self) -> tuple[int, np.ndarray]:
        """話している途中の音と、その先頭の時刻（ms）。話しているときだけ呼ぶ。"""
        return self._frames[0].index * FRAME_MS, np.concatenate([f.audio for f in self._frames])

    def cut_at(self, ms: float, latest_ms: float, reason: str) -> list[Segment]:
        """話している途中を、ms の近くの声が途切れた所で切る。もう区切ったあとの時刻なら何もしない。

        数字の語は終わりの時刻が早めに出るので、近くに途切れがなければ latest_ms まで探す。
        それでもなければ切らない（声の途中で切ると「2025」が「2020」になる）。
        """
        target, latest = int(ms // FRAME_MS), int(latest_ms // FRAME_MS)
        if not self._frames or not self._frames[0].index < target < self._frames[-1].index:
            return []
        quiet = [f for f in self._frames[:-1] if f.prob < self._threshold]
        near = [f for f in quiet if abs(f.index - target) <= self._early]
        near = near or [f for f in quiet if target < f.index <= latest]
        if not near:
            return []
        return [self._split(min(near, key=lambda f: (f.prob, abs(f.index - target))).index, reason)]

    def push(self, audio: np.ndarray, prob: float) -> list[Segment]:
        """512 サンプルを1つ渡す。区切れたら Segment を返す。"""
        frame = _Frame(self._index, audio, prob)
        self._index += 1
        voiced = prob >= self._threshold
        if not self._frames:
            self._before.append(frame)
            recent = list(self._before)[-self._start:]
            if len(recent) == self._start and all(f.prob >= self._threshold for f in recent):
                self._frames = list(self._before)
                self._before.clear()
                self._first_voice, self._last_voice = recent[0].index, frame.index
                self._continued = False
            return []
        self._frames.append(frame)
        if voiced:
            self._last_voice = frame.index
        elif frame.index - self._last_voice >= self._silence:
            return self._finish("silence")
        if frame.index - self._first_voice + 1 >= self._max:
            return [self._force_cut()]
        return []

    def flush(self) -> list[Segment]:
        return self._finish("flush") if self._frames else []

    def _make(self, frames: list[_Frame], speech_end: int, reason: str) -> Segment:
        return Segment(np.concatenate([f.audio for f in frames]), frames[0].index * FRAME_MS,
                       (frames[-1].index + 1) * FRAME_MS, (speech_end + 1) * FRAME_MS, reason)

    def _finish(self, reason: str) -> list[Segment]:
        frames, end = self._frames, self._last_voice + self._pad
        body = [f for f in frames if f.index <= end]
        self._frames = []
        # 使わなかった後ろの音は、次の区間の前の余白になる（同じ音を2回使わない）
        self._before.extend(f for f in frames if f.index > end)
        voiced = self._last_voice - self._first_voice + 1
        # 強制で区切った続きは、短くても文の終わりなので捨てない
        if voiced < (1 if self._continued else self._min):
            return []
        return [self._make(body, self._last_voice, reason)]

    def _force_cut(self) -> Segment:
        """最後の数秒でいちばん声らしくない枠の直後で切り、残りは次の区間として続ける。"""
        tail = self._frames[-self._search:-1]  # 1枠は残す（空にすると「続き」だと分からなくなる）
        return self._split(min(tail, key=lambda f: (f.prob, -f.index)).index, "max_len")

    def _split(self, cut: int, reason: str) -> Segment:
        """cut の枠までを区切りにし、残りは話の続きとして持ち越す。"""
        head = [f for f in self._frames if f.index <= cut]
        self._frames = [f for f in self._frames if f.index > cut]
        self._first_voice = cut + 1
        voiced = [f.index for f in self._frames if f.prob >= self._threshold]
        speech_end = max((f.index for f in head if f.prob >= self._threshold), default=cut)
        self._last_voice = voiced[-1] if voiced else cut
        self._continued = True
        return self._make(head, speech_end, reason)
