"""別に動かしておくサービス（Ollama、AivisSpeech）の状態。起動するのは Rust（apps/desktop/src-tauri/src/services.rs）。"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlsplit

import httpx

from .config import Config
from .engines.base import EngineError, TtsStyle
from .engines.llm_ollama import ModelInfo, OllamaLlm
from .engines.tts_voicevox_compat import VoicevoxCompatTts

# 公式のアプリが使うポート。つなぐ先を変えているなら別のソフトなので、起動も案内もしない
PORTS = {"ollama": 11434, "aivis": 10101}


def _answers(version: Callable[[], Any], close: Callable[[], None]) -> bool:
    try:
        version()
        return True
    except EngineError:
        return False
    finally:
        close()


def status(config: Config, transport: httpx.BaseTransport | None = None) -> list[dict[str, Any]]:
    wait = config["check"]["timeout_sec"]
    llm = OllamaLlm({**config["llm"], "first_token_timeout_sec": wait}, None, transport)
    tts = VoicevoxCompatTts({**config["tts"], "timeout_sec": wait}, transport)
    parts = [("ollama", "Ollama", "llm", llm), ("aivis", "AivisSpeech", "tts", tts)]
    with ThreadPoolExecutor() as pool:
        running = list(pool.map(lambda p: _answers(p[3].version, p[3].close), parts))
    return [{"app": app if urlsplit(config[section]["base_url"]).port == PORTS[app] else None,
             "name": name, "running": ok}
            for (app, name, section, _), ok in zip(parts, running, strict=True)]


def list_models(config: Config) -> list[ModelInfo]:
    client = OllamaLlm({**config["llm"], "first_token_timeout_sec": config["check"]["timeout_sec"]}, None)
    try:
        return client.models()
    finally:
        client.close()


def list_styles(config: Config) -> list[TtsStyle]:
    client = VoicevoxCompatTts({**config["tts"], "timeout_sec": config["check"]["timeout_sec"]})
    try:
        return client.styles()
    finally:
        client.close()
