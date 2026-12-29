"""設定の engine の名前から、使うエンジンを作る。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..config import Config, ConfigError
from .asr_faster_whisper import FasterWhisperAsr
from .base import AsrEngine, LlmEngine, TtsEngine
from .llm_ollama import OllamaLlm
from .tts_voicevox_compat import VoicevoxCompatTts

_KINDS: dict[str, dict[str, Callable[[dict[str, Any]], Any]]] = {
    "asr": {"faster_whisper": FasterWhisperAsr},
    "llm": {"ollama": OllamaLlm},
    "tts": {"voicevox_compat": VoicevoxCompatTts},
}


@dataclass(frozen=True)
class Engines:
    asr: AsrEngine
    llm: LlmEngine
    tts: TtsEngine

    def close(self) -> None:
        for engine in (self.asr, self.llm, self.tts):
            engine.close()


def create_engines(config: Config) -> Engines:
    made = {}
    for section, kinds in _KINDS.items():
        name = config[section]["engine"]
        if name not in kinds:
            raise ConfigError(f"[{section}] engine = {name} は使えません（使えるもの: {'、'.join(kinds)}）")
        made[section] = kinds[name](config[section])
    return Engines(**made)
