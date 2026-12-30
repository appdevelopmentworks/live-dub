"""テスト用の偽物。決まった時間だけ待って、決まった結果を返す。"""

from __future__ import annotations

import io
import time
import wave
from collections.abc import Callable, Collection

import numpy as np

from .base import AsrResult, EngineError, LlmResult, TtsResult, TtsStyle, Word

Sleep = Callable[[float], None]


def silent_wav(seconds: float, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\0\0" * round(seconds * rate))
    return buf.getvalue()


class _Fake:
    """error に例外を入れている間は、呼ぶたびにそれを投げる（落ちたエンジンのまね）。"""

    def __init__(self, delay_sec: float, sleep: Sleep):
        self.delay_sec = delay_sec
        self.error: EngineError | None = None
        self.calls = 0
        self._sleep = sleep

    def _work(self) -> None:
        self.calls += 1
        if self.error:
            raise self.error
        self._sleep(self.delay_sec)

    def close(self) -> None:
        pass


class FakeAsr(_Fake):
    def __init__(self, delay_sec: float = 0.0, texts: list[str] | None = None, sleep: Sleep = time.sleep):
        super().__init__(delay_sec, sleep)
        self.texts = texts or ["This is a test."]
        self.confirmed = 0
        self.prompts: list[str | None] = []

    def load(self) -> None:
        pass

    def transcribe(self, audio: np.ndarray, prompt: str | None = None, fast: bool = False) -> AsrResult:
        self._work()
        text = self.texts[self.confirmed % len(self.texts)]
        if not fast:
            self.confirmed += 1
            self.prompts.append(prompt)
        # 語は、音の長さに等しい間隔で並んでいることにする
        parts = text.split()
        step = len(audio) / 16000 / max(1, len(parts))
        words = tuple(Word(w, i * step, (i + 1) * step) for i, w in enumerate(parts))
        return AsrResult(text, avg_logprob=-0.2, no_speech_prob=0.01, words=words)


class FakeLlm(_Fake):
    def __init__(self, delay_sec: float = 0.0, text: str = "これはテストです。", summary: str = "テストです。",
                 sleep: Sleep = time.sleep):
        super().__init__(delay_sec, sleep)
        self.text, self.summary = text, summary
        self.messages: list[list[dict[str, str]]] = []
        self.dropped: set[str] = set()

    def warm_up(self, timeout_sec: float) -> None:
        if self.error:
            raise self.error

    def drop(self, models: Collection[str], timeout_sec: float) -> None:
        self.dropped |= set(models)

    def generate(self, messages: list[dict[str, str]]) -> LlmResult:
        self._work()
        self.messages.append(messages)
        text = self.summary if messages and "要点だけ" in messages[0]["content"] else self.text
        n = len(text)
        return LlmResult(text, self.delay_sec, self.delay_sec, self.delay_sec, n,
                         n / self.delay_sec if self.delay_sec else 0.0, 0, False)


class FakeTts(_Fake):
    """音の長さは「字数 ÷ 1秒あたりの字数 ÷ 速さ」。"""

    def __init__(self, delay_sec: float = 0.0, chars_per_sec: float = 6.0, sleep: Sleep = time.sleep):
        super().__init__(delay_sec, sleep)
        self.chars_per_sec = chars_per_sec
        self.voices = [TtsStyle("偽物", "ノーマル", 1), TtsStyle("偽物", "ささやき", 2), TtsStyle("別人", "ノーマル", 3)]
        self.asked: list[tuple[str, int, float]] = []  # (文, 話者の id, 速さ)

    def styles(self) -> list[TtsStyle]:
        if self.error:
            raise self.error
        return self.voices

    def synthesize(self, text: str, style_id: int, speed: float) -> TtsResult:
        self._work()
        self.asked.append((text, style_id, speed))
        sec = len(text) / self.chars_per_sec / speed
        return TtsResult(silent_wav(sec), sec)
