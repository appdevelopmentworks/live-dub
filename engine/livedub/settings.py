"""画面で変えられる設定。SQLite の settings 表に残し、次の起動でも使う。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import Config
from .store import Store

EDITABLE = ("llm.model", "services.auto_start", "voice.save", "voice.export_dir")


def current(config: Config) -> dict[str, Any]:
    return {key: config[section][name] for key in EDITABLE for section, _, name in [key.partition(".")]}


def read_saved(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    store = Store(path)
    try:
        return store.settings()
    finally:
        store.close()
