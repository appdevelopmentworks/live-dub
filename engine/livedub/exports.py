"""書き出すファイルの置き場所（WAV、字幕、用語集で共通）。"""

from __future__ import annotations

import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Config


class ExportError(RuntimeError):
    """書き出せない。message は画面にそのまま出せる日本語にする。"""


def downloads_dir() -> Path:
    """ダウンロードフォルダー。場所を変えている人もいるので、Windows に聞く。"""
    if sys.platform == "win32":
        import ctypes

        folder_id = uuid.UUID("374DE290-123F-4565-9164-39C4925E467B").bytes_le  # FOLDERID_Downloads
        found = ctypes.c_wchar_p()
        ok = ctypes.windll.shell32.SHGetKnownFolderPath(folder_id, 0, None, ctypes.byref(found)) == 0
        path = found.value
        ctypes.windll.ole32.CoTaskMemFree(found)
        if ok and path:
            return Path(path)
    return Path.home() / "Downloads"


def export_dir(config: Config) -> Path:
    """フォルダーがなくなっていたら、黙って別の場所には書かない。"""
    chosen = config["export"]["dir"]
    folder = Path(chosen) if chosen else downloads_dir()
    if not folder.is_dir():
        raise ExportError(f"書き出し先のフォルダーがありません: {folder}（「設定」で選び直してください）")
    return folder


def session_file(config: Config, session: dict[str, Any], suffix: str) -> Path:
    """例 LiveDub_2026-12-29_2300_57.ja.srt"""
    started = datetime.fromisoformat(session["started_at"])
    return export_dir(config) / f"LiveDub_{started:%Y-%m-%d_%H%M}_{session['id']}{suffix}"


def write(path: Path, data: bytes) -> Path:
    try:
        path.write_bytes(data)
    except OSError as e:
        raise ExportError(f"書き出せません: {e}") from e
    return path
