"""単語誤り率（WER）を出す（docs/measurement.md M4）。食い違いも一覧にする。

    uv run python ..\\tools\\wer.py --ref ..\\samples\\lecture01.srt --hyp session:50 --hyp ..\\measurements\\raw\\lecture01_lc.txt

--ref は人が付けた字幕（srt / vtt / txt）。--hyp は LiveDub のセッション（session:番号）か、
livecaptions_dump.ps1 が書き出したもの（名前が _lc.txt で終わる）か、ただの文字のファイル。
途中まで流したときは --prefix を付け、正解の余った終わりを数えない。
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "data" / "livedub.sqlite"

_ONES = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen".split())}
_TENS = {w: i * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_SCALES = {"hundred": 100, "thousand": 1000, "million": 1_000_000, "billion": 1_000_000_000}


def _numbers(words: Sequence[str]) -> list[str]:
    """数の言葉を数字にそろえる（twenty five → 25、twenty twenty five → 2025、three hundred and five → 305）。"""
    out: list[str] = []
    i = 0
    while i < len(words):
        total, current, start = 0, None, i
        parts: list[int] = []  # 「twenty | twenty five」のように、続けて言った2けたの数
        while i < len(words):
            w = words[i]
            if w in _TENS or w in _ONES:
                n = _TENS.get(w, _ONES.get(w, 0))
                if current is None or (current % 100 == 0 and current >= 100):
                    current = (current or 0) + n
                elif current % 100 >= 20 and current % 10 == 0 and 0 < n < 10:
                    current += n
                elif 10 <= current <= 99 and n >= 10 and not parts and not total:
                    parts.append(current)
                    current = n
                else:
                    break
            elif w in _SCALES and (current is not None or i == start):
                if w == "hundred":
                    current = (current or 1) * 100
                else:
                    total, current = total + (current or 1) * _SCALES[w], None
            elif w == "and" and (current % 100 == 0 if current else total) and i + 1 < len(words) and (
                    words[i + 1] in _TENS or words[i + 1] in _ONES):
                pass
            else:
                break
            i += 1
        if i == start:
            out.append(words[i])
            i += 1
        else:
            out.append("".join(map(str, parts)) + str(total + (current or 0)))
    return out


def normalize(text: str) -> list[str]:
    text = text.lower().replace("’", "'")
    text = re.sub(r"\[[^\]]*\]|\([^)]*\)|♪", " ", text)  # [Music] などの、声ではないもの
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)
    text = re.sub(r"\$(\d+(?:\.\d+)?)", r"\1 dollars", text).replace("%", " percent")
    text = re.sub(r"(?<=\d)\.(?=\d)", "点", text)  # 4.2 の点は残す
    return _numbers(re.findall(r"[a-z0-9点]+(?:'[a-z]+)*", text))


def merge_captions(lines: Sequence[str]) -> str:
    """ライブキャプションの字幕を1本につなぐ。字幕は伸びながら終わりのほうが直され、古い行は上から消えていく。"""
    said: list[str] = []
    keys: list[str] = []
    for line in lines:
        words = line.split()
        new = [re.sub(r"\W", "", w).lower() for w in words]
        for skip in range(min(12, len(new))):
            n = min(3, len(new) - skip)
            at = next((i for i in range(len(keys) - n, -1, -1) if keys[i:i + n] == new[skip:skip + n]), None)
            if at is not None:
                said[at:], keys[at:] = words[skip:], new[skip:]
                break
        else:
            if len(said) <= 5:  # 出始めは、全部書き直されることがある
                said, keys = [], []
            said, keys = said + words, keys + new
    return " ".join(said)


def _join(pairs: list[tuple[str, str, int]]) -> list[tuple[str, str, int]]:
    """分かち書きだけの違い（wait list と waitlist）を、同じとみなす。"""
    out, i = [], 0
    while i < len(pairs):
        for end in range(min(len(pairs), i + 4), i + 1, -1):
            ref, hyp = ("".join(p[side] for p in pairs[i:end]) for side in (0, 1))
            if ref == hyp and any(r != h for r, h, _ in pairs[i:end]):
                out += [(r, r, at) for r, _, at in pairs[i:end] if r]
                break
        else:
            out.append(pairs[i])
            end = i + 1
        i = end
    return out


def align(ref: Sequence[str], hyp: Sequence[str], prefix: bool = False) -> list[tuple[str, str, int]]:
    """(正解の語, 出た語, 正解での位置) の列。抜けと余分は空文字。prefix なら、正解の終わりが余っても数えない。"""
    rows = [list(range(len(hyp) + 1))]
    for i, r in enumerate(ref, 1):
        row = [i]
        for j, h in enumerate(hyp, 1):
            row.append(min(rows[i - 1][j] + 1, row[j - 1] + 1, rows[i - 1][j - 1] + (r != h)))
        rows.append(row)
    i, j = len(ref), len(hyp)
    if prefix:
        i = min(range(1, len(ref) + 1), key=lambda k: (rows[k][j], -k))
    out = []
    while i or j:
        if i and j and rows[i][j] == rows[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]):
            i, j = i - 1, j - 1
            out.append((ref[i], hyp[j], i))
        elif i and rows[i][j] == rows[i - 1][j] + 1:
            i -= 1
            out.append((ref[i], "", i))
        else:
            j -= 1
            out.append(("", hyp[j], i))
    return _join(out[::-1])


def read_ref(path: Path) -> str:
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() in (".srt", ".vtt"):
        lines = [x for x in text.splitlines() if "-->" not in x and not x.strip().isdigit() and x.strip() != "WEBVTT"]
        text = re.sub(r"<[^>]+>", "", " ".join(lines))
    return text


def read_hyp(source: str) -> str:
    if source.startswith("session:"):
        with sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True) as db:
            rows = db.execute("SELECT text FROM segments WHERE session_id=? AND dropped=0 ORDER BY audio_start_ms",
                              (int(source.removeprefix("session:")),))
            return " ".join(t for (t,) in rows if t)
    text = Path(source).read_text(encoding="utf-8-sig")
    return merge_captions(text.splitlines()) if source.endswith("_lc.txt") else text


def show(pairs: list[tuple[str, str, int]]) -> list[str]:
    """食い違いを、前後3語を付けて並べる。"""
    out, i = [], 0
    while i < len(pairs):
        if pairs[i][0] == pairs[i][1]:
            i += 1
            continue
        end = i
        while end < len(pairs) and pairs[end][0] != pairs[end][1]:
            end += 1
        before, after = (" ".join(r for r, _, _ in part) for part in (pairs[max(0, i - 3):i], pairs[end:end + 3]))
        ref, hyp = (" ".join(filter(None, side)) or "（なし）" for side in list(zip(*pairs[i:end], strict=True))[:2])
        out.append(f"{before} [{ref} → {hyp}] {after}".strip().replace("点", "."))
        i = end
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ref", required=True, type=Path)
    parser.add_argument("--hyp", required=True, action="append")
    parser.add_argument("--prefix", action="store_true")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ref = normalize(read_ref(args.ref))
    for source in args.hyp:
        pairs = align(ref, normalize(read_hyp(source)), args.prefix)
        wrong = sum(bool(r and h and r != h) for r, h, _ in pairs)
        missing, extra = sum(not h for _, h, _ in pairs), sum(not r for r, _, _ in pairs)
        total = sum(bool(r) for r, _, _ in pairs)
        print(f"{source}: WER {(wrong + missing + extra) / max(1, total):.1%}"
              f"（{total} 語中、違う {wrong}・抜け {missing}・余分 {extra}）")
        print("\n".join(f"  {line}" for line in show(pairs)))


if __name__ == "__main__":
    main()
