"""過去のセッションの一覧、中身、字幕の書き出し、消去。"""

from __future__ import annotations

import re
import statistics
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Config
from .exports import ExportError, session_file, write
from .recording import session_dir
from .store import Store
from .subtitles import SUFFIX, to_markdown, to_srt

SENTENCE_FILE = re.compile(r"\d{6,}\.wav")


def _voices(config: Config, session_id: int) -> list[Path]:
    folder = session_dir(config, session_id) / "tts"
    return [p for p in folder.iterdir() if SENTENCE_FILE.fullmatch(p.name)] if folder.is_dir() else []


def _length_sec(row: dict[str, Any]) -> float:
    """異常終了したセッションには終わりの時刻がないので、最後の文までとする。"""
    if row["ended_at"]:
        return (datetime.fromisoformat(row["ended_at"]) - datetime.fromisoformat(row["started_at"])).total_seconds()
    return (row["last_ms"] or 0) / 1000


def sessions(config: Config, store: Store) -> list[dict[str, Any]]:
    """新しい順。"""
    lags = store.lags_ms()
    return [{"id": s["id"], "started_at": s["started_at"], "source_name": s["source_name"], "note": s["note"] or "",
             "sec": _length_sec(s), "sentences": s["sentences"], "voices": len(_voices(config, s["id"])),
             "lag_sec": statistics.median(lags[s["id"]]) / 1000 if s["id"] in lags else None}
            for s in store.sessions()]


def find_session(store: Store, session_id: int) -> dict[str, Any]:
    if session_id < 1 or (found := store.session(session_id)) is None:
        raise ExportError(f"セッション {session_id} の記録がありません")
    return found


def lines(store: Store, session_id: int) -> list[dict[str, Any]]:
    find_session(store, session_id)
    return [{"id": u["id"], "start_ms": u["src_start_ms"], "en": u["src_text"], "ja": u["ja_text"], "mode": u["mode"]}
            for u in store.utterances(session_id)]


def export_subtitles(config: Config, store: Store, session_id: int, kind: str) -> Path:
    if kind not in SUFFIX:
        raise ExportError(f"書き出せない形式です: {kind}")
    session, rows = find_session(store, session_id), store.utterances(session_id)
    text = to_markdown(session, rows) if kind == "md" else to_srt(rows, kind, config["export"]["min_cue_sec"])
    if not rows or not text:
        raise ExportError("このセッションには、書き出す字幕がありません")
    return write(session_file(config, session, SUFFIX[kind]), text.encode())


def delete(config: Config, store: Store, session_id: int) -> None:
    """記録と文ごとの WAV を消す。ほかのファイル（書き出したものなど）には触らない。"""
    find_session(store, session_id)
    folder = session_dir(config, session_id)
    try:
        for p in _voices(config, session_id):
            p.unlink()
        for d in (folder / "tts", folder):
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()
    except OSError as e:  # 記録はまだ残っているので、もう一度試せる
        raise ExportError(f"音声のファイルを消せません（再生中なら閉じてください）: {e}") from e
    store.delete_session(session_id)
