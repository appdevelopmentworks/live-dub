"""テスト用の偽物。決まった時間だけ待って、決まった結果を返す。"""

from __future__ import annotations

import io
import time
import wave

import numpy as np

from .base import AsrResult, LlmResult, TtsResult, TtsStyle


def silent_wav(seconds: float, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\0\0" * round(seconds * rate))
    return buf.getvalue()


class FakeAsr:
    def __init__(self, delay_sec: float = 0.0, texts: list[str] | None = None):
        self.delay_sec = delay_sec
        self.texts = texts or ["This is a test."]
        self.calls = 0

    def load(self) -> None:
        pass

    def transcribe(self, audio: np.ndarray, prompt: str | None = None) -> AsrResult:
        time.sleep(self.delay_sec)
        text = self.texts[self.calls % len(self.texts)]
        self.calls += 1
        return AsrResult(text, avg_logprob=-0.2, no_speech_prob=0.01)

    def close(self) -> None:
        pass


class FakeLlm:
    def __init__(self, delay_sec: float = 0.0, text: str = "これはテストです。"):
        self.delay_sec = delay_sec
        self.text = text

    def generate(self, messages: list[dict[str, str]]) -> LlmResult:
        time.sleep(self.delay_sec)
        n = len(self.text)
        return LlmResult(self.text, self.delay_sec, self.delay_sec, self.delay_sec, n,
                         n / self.delay_sec if self.delay_sec else 0.0, 0, False)

    def close(self) -> None:
        pass


class FakeTts:
    """音の長さは「字数 ÷ 1秒あたりの字数 ÷ 速さ」。"""

    def __init__(self, delay_sec: float = 0.0, chars_per_sec: float = 6.0):
        self.delay_sec = delay_sec
        self.chars_per_sec = chars_per_sec

    def styles(self) -> list[TtsStyle]:
        return [TtsStyle("偽物", "ノーマル", 1)]

    def synthesize(self, text: str, style_id: int, speed: float) -> TtsResult:
        time.sleep(self.delay_sec)
        sec = len(text) / self.chars_per_sec / speed
        return TtsResult(silent_wav(sec), sec)

    def close(self) -> None:
        pass
