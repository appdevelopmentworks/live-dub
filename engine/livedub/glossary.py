"""用語集（docs/pipeline.md §6.5）。英語の語は文字起こしのヒントに、訳は翻訳の決まりに使う。"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from typing import Any

HEADER = ("英語", "訳", "メモ")
HEADERS = {("英語", "訳"), ("en", "ja"), ("english", "japanese")}


class GlossaryError(ValueError):
    """用語として使えない。message は画面にそのまま出せる日本語にする。"""


def clean(text: Any) -> str:
    """前後の空白を取り、改行と続いた空白は1つの空白にする（プロンプトの1行に収めるため）。"""
    return " ".join(str(text or "").split())


def term(en: Any, ja: Any, note: Any = "") -> dict[str, str]:
    out = {"en": clean(en), "ja": clean(ja), "note": clean(note)}
    if not out["en"] or not out["ja"]:
        raise GlossaryError("英語と訳の両方を入れてください")
    return out


def parse_csv(data: bytes) -> tuple[list[dict[str, str]], int]:
    """(用語, 飛ばした行の数)。日本語の Excel が保存する Shift_JIS も読む。"""
    for encoding in ("utf-8-sig", "cp932"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise GlossaryError("文字の形式が分からない CSV です。UTF-8 で保存し直してください")
    terms, skipped = [], 0
    try:
        for i, row in enumerate(csv.reader(io.StringIO(text, newline=""), strict=True)):
            if not any(map(clean, row)):
                continue
            if i == 0 and tuple(clean(c).lower() for c in row[:2]) in HEADERS:
                continue
            try:
                terms.append(term(*(row + ["", ""])[:3]))
            except GlossaryError:
                skipped += 1
    except csv.Error as e:
        raise GlossaryError(f"CSV として読めません: {e}") from e
    return terms, skipped


def to_csv(terms: Iterable[dict[str, str]]) -> bytes:
    """Excel でそのまま開けるように、BOM を付ける。"""
    out = io.StringIO(newline="")
    w = csv.writer(out)
    w.writerow(HEADER)
    w.writerows((t["en"], t["ja"], t["note"]) for t in terms)
    return out.getvalue().encode("utf-8-sig")
