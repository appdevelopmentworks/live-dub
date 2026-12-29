"""記録した時刻から、遅れと内訳を計算する（docs/pipeline.md §10）。"""

from __future__ import annotations

import statistics
from collections.abc import Mapping, Sequence
from typing import Any

# (名前, 始まりの列, 終わりの列)。つなげると src_end → play_start になり、合計が遅れと一致する
SECTIONS = [
    ("区切り待ち", "src_end_ms", "cut_ms"),
    ("文字起こしの待ち", "cut_ms", "asr_start_ms"),
    ("文字起こし", "asr_start_ms", "asr_end_ms"),
    ("保留", "asr_end_ms", "ready_ms"),
    ("翻訳の待ち", "ready_ms", "llm_start_ms"),
    ("翻訳", "llm_start_ms", "llm_end_ms"),
    ("合成の待ち", "llm_end_ms", "tts_start_ms"),
    ("合成", "tts_start_ms", "tts_end_ms"),
    ("再生の待ち", "tts_end_ms", "play_start_ms"),
]


def percentile(values: Sequence[float], q: float) -> float:
    """小さい順に並べて q の位置にある値（間は直線でつなぐ）。"""
    s = sorted(values)
    pos = (len(s) - 1) * q
    low = int(pos)
    return s[low] + (s[min(low + 1, len(s) - 1)] - s[low]) * (pos - low)


def lag_sec(row: Mapping[str, Any]) -> float | None:
    if row["play_start_ms"] is None:
        return None
    return (row["play_start_ms"] - row["src_end_ms"]) / 1000


def from_start_sec(row: Mapping[str, Any]) -> float | None:
    """その文を話し始めてから、日本語の声が出るまで。長い文ほど延びるので、体感のずれに近い。"""
    if row["play_start_ms"] is None:
        return None
    return (row["play_start_ms"] - row["src_start_ms"]) / 1000


def sections_sec(row: Mapping[str, Any]) -> dict[str, float] | None:
    """1文の内訳。row は文の列に、最後の区切りの cut_ms・asr_start_ms・asr_end_ms を足したもの。"""
    if any(row[c] is None for _, a, b in SECTIONS for c in (a, b)):
        return None
    return {name: (row[b] - row[a]) / 1000 for name, a, b in SECTIONS}


def summarize(rows: Sequence[Mapping[str, Any]], edge_sec: float = 300) -> dict[str, Any]:
    """1セッション分の M1 の数字。読み上げた文がなければ lag は None。"""
    spoken = [r for r in rows if r["play_start_ms"] is not None]
    modes: dict[str, int] = {}
    for r in rows:
        modes[r["mode"]] = modes.get(r["mode"], 0) + 1
    out: dict[str, Any] = {"count": len(rows), "spoken": len(spoken), "modes": modes, "lag": None}
    if not spoken:
        return out
    lags = [lag_sec(r) for r in spoken]
    out["lag"] = {"median": statistics.median(lags), "p90": percentile(lags, 0.9), "max": max(lags)}
    starts = [from_start_sec(r) for r in spoken]
    out["from_start"] = {"median": statistics.median(starts), "p90": percentile(starts, 0.9), "max": max(starts)}
    parts = [p for p in map(sections_sec, spoken) if p]
    out["sections"] = {n: {"mean": statistics.fmean(p[n] for p in parts), "p90": percentile([p[n] for p in parts], 0.9)}
                       for n, _, _ in SECTIONS} if parts else {}
    start, end = min(r["src_end_ms"] for r in spoken), max(r["src_end_ms"] for r in spoken)
    first = [lag_sec(r) for r in spoken if r["src_end_ms"] < start + edge_sec * 1000]
    last = [lag_sec(r) for r in spoken if r["src_end_ms"] > end - edge_sec * 1000]
    out["first"], out["last"] = statistics.median(first), statistics.median(last)
    out["edges_overlap"] = end - start < 2 * edge_sec * 1000
    levels = [r["level"] for r in rows if r["level"] is not None]
    out["levels"] = {n: levels.count(n) / len(levels) for n in range(4)} if levels else {}
    return out
