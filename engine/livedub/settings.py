"""画面で変えられる設定。SQLite の settings 表に残し、次の起動でも使う。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Config, ConfigError
from .models import CHOICES
from .pipeline.translate import STYLES
from .store import Store


@dataclass(frozen=True)
class Range:
    low: float
    high: float
    whole: bool = False  # 整数だけ


# None は、種類（文字、オン・オフ）だけを確かめる項目
EDITABLE: dict[str, Range | tuple[str, ...] | None] = {
    "llm.model": None,
    "llm.style": tuple(STYLES),
    "llm.context_pairs": Range(0, 6, whole=True),
    "tts.speaker_name": None,
    "tts.style_name": None,
    "tts.base_speed": Range(0.5, 2.0),  # AivisSpeech の speedScale が受け付ける範囲
    "tts.max_speed": Range(0.5, 2.0),
    "tts.output_device": None,
    "vad.silence_end_ms": Range(200, 1500, whole=True),
    "vad.max_segment_sec": Range(4, 15),
    "asr.model": tuple(CHOICES),  # この PC にあるかは、保存するときに確かめる
    "asr.partial_enabled": None,
    "pacing.summary_lag_sec": Range(3, 20),
    "pacing.skip_enabled": None,
    "pacing.max_lag_sec": Range(8, 60),  # 飛ばすのをやめる遅れ（skip_target_lag_sec = 6）より大きくする
    "duck.release_ms": Range(0, 3000, whole=True),
    "overlay.enabled": None,
    "overlay.always_on_top": None,
    "overlay.opacity": Range(0.2, 1.0),
    "overlay.font_ja_px": Range(16, 72, whole=True),
    "overlay.font_en_px": Range(13, 48, whole=True),
    "overlay.show_en": None,
    "hotkeys.pause_speak": None,  # 使えるキーかどうかは、登録する Rust が確かめる
    "services.auto_start": None,
    "voice.save": None,
    "export.dir": None,
}

# 動いている間に変えても、次に合成する文から効くもの（tts の項目名）
LIVE_TTS = ("speaker_name", "style_name", "base_speed", "max_speed")


def _get(data: Mapping[str, Any], key: str) -> Any:
    section, _, name = key.partition(".")
    return data[section][name]


def current(config: Config) -> dict[str, Any]:
    return {key: _get(config.data, key) for key in EDITABLE}


def ranges(config: Config) -> dict[str, dict[str, float]]:
    """数値の項目の、選べる範囲と初期値。"""
    return {key: {"min": rule.low, "max": rule.high, "initial": _get(config.initial or config.data, key)}
            for key, rule in EDITABLE.items() if isinstance(rule, Range)}


def check_value(key: str, value: Any) -> None:
    if key not in EDITABLE:
        raise ConfigError(f"変えられない設定です: {key}")
    rule = EDITABLE[key]
    if isinstance(rule, Range):
        kinds = (int,) if rule.whole else (int, float)
        if type(value) not in kinds or not rule.low <= value <= rule.high:
            raise ConfigError(f"{rule.low:g} から {rule.high:g} までの{'整数' if rule.whole else '数'}にしてください: {key} = {value!r}")
    elif rule is not None and value not in rule:
        raise ConfigError(f"選べない値です: {key} = {value!r}")


def read_saved(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    store = Store(path)
    try:
        return store.settings()
    finally:
        store.close()
