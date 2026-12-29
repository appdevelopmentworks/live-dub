"""文字起こし・翻訳・読み上げの共通インターフェース。

どれも呼び出しが終わるまで待つ形（同期）。パイプラインは段ごとに専用のスレッドで1つずつ呼ぶ。
時間はすべて「呼び出した時刻からの秒」で返し、時計の扱いは呼ぶ側に任せる。
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import Protocol

import numpy as np


class EngineError(RuntimeError):
    """エンジンが使えない。message は画面にそのまま出せる日本語にする。"""


class EngineUnavailable(EngineError):
    """つながらない。時間をおいてつなぎ直せば直る見込みがある。"""


@dataclass(frozen=True)
class Word:
    """空白で区切った1語。時刻は、渡した音の先頭からの秒。"""

    text: str
    start: float
    end: float


@dataclass(frozen=True)
class AsrResult:
    text: str
    avg_logprob: float
    no_speech_prob: float
    words: tuple[Word, ...] = ()


@dataclass(frozen=True)
class LlmResult:
    text: str
    first_token_sec: float | None  # 考えた内容も含めた最初のトークン
    first_text_sec: float | None  # 訳の最初の文字
    total_sec: float
    output_tokens: int  # 考えた分も含む
    tokens_per_sec: float
    thinking_chars: int
    truncated: bool  # num_predict に達して途中で切れた


@dataclass(frozen=True)
class TtsStyle:
    speaker_name: str
    style_name: str
    style_id: int


@dataclass(frozen=True)
class TtsResult:
    wav: bytes
    audio_sec: float


def pick_style(styles: list[TtsStyle], speaker: str, style: str) -> TtsStyle:
    """名前から話者を選ぶ（id は固定ではない）。どちらも空なら一覧の先頭。"""
    for s in styles:
        if speaker in ("", s.speaker_name) and style in ("", s.style_name):
            return s
    raise EngineError(f"話者「{speaker}」のスタイル「{style}」が見つかりません" if styles
                      else "読み上げのエンジンに話者が1つも入っていません")


class AsrEngine(Protocol):
    def load(self) -> None: ...
    def transcribe(self, audio: np.ndarray, prompt: str | None = None, fast: bool = False) -> AsrResult:
        """audio は 16kHz・モノラル・float32。fast は途中の字幕用（精度より速さ）。"""
        ...
    def close(self) -> None: ...


class LlmEngine(Protocol):
    def warm_up(self, timeout_sec: float) -> None: ...
    def generate(self, messages: list[dict[str, str]]) -> LlmResult: ...
    def drop(self, models: Collection[str], timeout_sec: float) -> None:
        """前に使っていたモデルが載ったままなら、降ろす。"""
        ...
    def close(self) -> None: ...


class TtsEngine(Protocol):
    def styles(self) -> list[TtsStyle]: ...
    def synthesize(self, text: str, style_id: int, speed: float) -> TtsResult: ...
    def close(self) -> None: ...
