"""字幕の書き出し（SRT、Markdown）。時刻は、英語の声が出ていた時刻。純粋な関数だけを置く。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any

SUFFIX = {"srt-ja": ".ja.srt", "srt-en": ".en.srt", "srt-both": ".ja-en.srt", "md": ".md"}


def cues(rows: Sequence[dict[str, Any]], kind: str, min_sec: float) -> list[tuple[int, int, str]]:
    """(始まり, 終わり, 文字)。短い文は、次の文が始まるまでの間で min_sec まで延ばす。"""
    found = []
    for r in sorted(rows, key=lambda r: r["src_start_ms"]):
        lines = {"srt-ja": [r["ja_text"]], "srt-en": [r["src_text"]], "srt-both": [r["ja_text"], r["src_text"]]}[kind]
        if text := "\n".join(filter(None, lines)):
            found.append((r["src_start_ms"], r["src_end_ms"], text))
    out = []
    for i, (start, end, text) in enumerate(found):
        end = max(end, start + round(min_sec * 1000))
        if i + 1 < len(found) and found[i + 1][0] > start:
            end = min(end, found[i + 1][0])  # 次の字幕と重ねない
        out.append((start, end, text))
    return out


def _stamp(ms: int) -> str:
    s, ms = divmod(ms, 1000)
    return f"{s // 3600:02}:{s // 60 % 60:02}:{s % 60:02},{ms:03}"


def to_srt(rows: Sequence[dict[str, Any]], kind: str, min_sec: float) -> str:
    return "\n".join(f"{i}\n{_stamp(a)} --> {_stamp(b)}\n{text}\n" for i, (a, b, text) in enumerate(cues(rows, kind, min_sec), 1))


def _plain(text: str) -> str:
    """Markdown の記号として働かないようにする。"""
    return re.sub(r"([\\`*_<>\[\]#|~])", r"\\\1", text)


def to_markdown(session: dict[str, Any], rows: Sequence[dict[str, Any]]) -> str:
    started = datetime.fromisoformat(session["started_at"])
    out = [f"# LiveDub 字幕 {started:%Y-%m-%d %H:%M}", f"取り込み元：{_plain(session['source_name'] or '')}"]
    for r in sorted(rows, key=lambda r: r["src_start_ms"]):
        s = r["src_start_ms"] // 1000
        time = f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60:02}:{s % 60:02}"
        out.append(f"**{time}** " + "  \n".join(_plain(t) for t in (r["ja_text"], r["src_text"]) if t))
    return "\n\n".join(out) + "\n"
