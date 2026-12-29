"""無音や音楽から Whisper が作った文を見分ける（docs/pipeline.md §4.1）。"""

from __future__ import annotations

import re
from typing import Any

import numpy as np

from ..engines.base import AsrResult


def rms_dbfs(audio: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(audio)))) if len(audio) else 0.0
    return float(20 * np.log10(rms)) if rms > 0 else float("-inf")


def words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.lower())


def is_looping(tokens: list[str], min_words: int, min_count: int) -> bool:
    """min_words 語以上の同じ並びが、続けて min_count 回以上出てくるか。"""
    for size in range(min_words, len(tokens) // min_count + 1):
        for start in range(len(tokens) - size * min_count + 1):
            block = tokens[start:start + size]
            if all(tokens[start + size * k:start + size * (k + 1)] == block for k in range(1, min_count)):
                return True
    return False


def drop_reason(result: AsrResult, rms: float, sec: float, asr: dict[str, Any]) -> str | None:
    """捨てる理由。None なら使う。"""
    tokens = words(result.text)
    if not tokens:
        return "empty"
    if result.no_speech_prob > asr["drop_no_speech_prob"] and result.avg_logprob < asr["drop_avg_logprob"]:
        return "no_speech"
    if rms < asr["drop_min_rms_dbfs"]:
        return "quiet"
    if sec < asr["drop_phrase_max_sec"]:
        for phrase in map(words, asr["hallucination_phrases"]):
            if tokens[:len(phrase)] == phrase:
                return "phrase"
    if is_looping(tokens, asr["drop_repeat_words"], asr["drop_repeat_count"]):
        return "loop"
    return None
