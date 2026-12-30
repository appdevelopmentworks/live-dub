"""設定の engine の名前から、使うエンジンを作る。"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..config import Config, ConfigError
from .asr_faster_whisper import FasterWhisperAsr
from .asr_mlx_whisper import MlxWhisperAsr
from .base import AsrEngine, LlmEngine, TtsEngine
from .llm_ollama import OllamaLlm
from .tts_voicevox_compat import VoicevoxCompatTts

_KINDS: dict[str, dict[str, Callable[[dict[str, Any]], Any]]] = {
    "asr": {"faster_whisper": FasterWhisperAsr, "mlx_whisper": MlxWhisperAsr},
    "llm": {"ollama": OllamaLlm},
    "tts": {"voicevox_compat": VoicevoxCompatTts},
}



def asr_engine(asr: dict[str, Any]) -> str:
    """auto なら、この PC に合うもの。faster-whisper は Mac の GPU を使えない。"""
    if asr["engine"] != "auto":
        return asr["engine"]
    return "mlx_whisper" if sys.platform == "darwin" else "faster_whisper"


def _create(config: Config, section: str, name: str) -> Any:
    kinds = _KINDS[section]
    if name not in kinds:
        raise ConfigError(f"[{section}] engine = {name} は使えません（使えるもの: {'、'.join(kinds)}）")
    return kinds[name](config[section])


def create_asr(config: Config) -> AsrEngine:
    return _create(config, "asr", asr_engine(config["asr"]))


@dataclass(frozen=True)
class Engines:
    asr: AsrEngine
    llm: LlmEngine
    tts: TtsEngine

    def close(self) -> None:
        for engine in (self.asr, self.llm, self.tts):
            engine.close()


def create_engines(config: Config) -> Engines:
    return Engines(create_asr(config), *(_create(config, s, config[s]["engine"]) for s in ("llm", "tts")))
