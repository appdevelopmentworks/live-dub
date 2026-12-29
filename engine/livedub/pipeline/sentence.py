"""文字起こしの結果を、訳す単位（文）に組み直す（docs/pipeline.md §5）。時刻は引数で受け取る。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_END = re.compile(r"[.?!]+[\"'”’)\]]*$")
_ELLIPSIS = re.compile(r"(\.{2,}|…)[\"'”’)\]]*$")
_DOTTED = re.compile(r"^[\"'“‘(\[]*([A-Za-z]\.)+[,;:]?$")  # U.S. / e.g. / J.
_CONJUNCTIONS = {"and", "but", "so", "because", "which"}


@dataclass(frozen=True)
class Source:
    """文字起こしにかけた区切り1つ分の時刻。"""

    segment_id: int
    start_ms: int
    speech_end_ms: int


@dataclass(frozen=True)
class Sentence:
    text: str
    segment_ids: tuple[int, ...]
    src_start_ms: int
    src_end_ms: int
    filler: bool = False  # 相づちだけ。訳さず字幕にだけ出す


Token = tuple[str, Source]


class SentenceBuilder:
    def __init__(self, cfg: dict[str, Any]):
        self._cfg = cfg
        self._abbr = set(cfg["abbreviations"])
        self._filler = set(cfg["filler_words"])
        self._held: list[Token] = []  # 文末がまだ来ていない語
        self._held_deadline = 0.0
        self._unsure_end = False  # 保留の最後の句点は、強制の区切りで付いただけかもしれない
        self._short: list[Token] = []  # 次の文とつなぐのを待っている短い文
        self._short_deadline = 0.0

    @property
    def next_deadline_ms(self) -> float | None:
        """次に tick を呼んでほしい時刻。"""
        times = [t for t, waiting in ((self._held_deadline, self._held), (self._short_deadline, self._short)) if waiting]
        return min(times, default=None)

    def add(self, text: str, src: Source, cut_reason: str, now_ms: float) -> list[Sentence]:
        out: list[Sentence] = []
        if self._held and src.start_ms - self._held[-1][1].speech_end_ms >= self._cfg["paragraph_gap_sec"] * 1000:
            out += self._release_held(now_ms)
        new: list[Token] = [(w, src) for w in text.split()]
        if not new:
            return out
        if self._unsure_end and self._held and new[0][0][:1].islower():
            word, s = self._held[-1]
            self._held[-1] = (_END.sub("", word), s)  # 小文字で続いたので、文は終わっていなかった
        self._unsure_end = False
        tokens = self._held + new
        # 強制の区切りの最後の句点は信じず、次の区切りを見てから決める
        unsure = cut_reason == "max_len" and self._is_end(tokens[-1][0])
        self._held = []
        current: list[Token] = []
        for i, (word, s) in enumerate(tokens):
            last = i == len(tokens) - 1
            if _ELLIPSIS.search(word) and not last:
                word = _ELLIPSIS.sub("", word)  # 言いかけの「...」は、続きが来たら取る
            if word:
                current.append((word, s))
            if current and self._is_end(word) and not (last and unsure):
                out += self._confirm(current, now_ms)
                current = []
        while len(current) > self._cfg["max_words"]:
            cut = self._cut_long(current)
            out += self._confirm(current[:cut], now_ms)
            current = current[cut:]
        if current:
            self._held, self._unsure_end = current, unsure
            self._held_deadline = now_ms + self._cfg["hold_max_sec"] * 1000
        return out

    def tick(self, now_ms: float) -> list[Sentence]:
        out: list[Sentence] = []
        if self._held and now_ms >= self._held_deadline:
            out += self._release_held(now_ms)
        if self._short and now_ms >= self._short_deadline:
            out += self._release_short()
        return out

    def flush(self, now_ms: float) -> list[Sentence]:
        return self._release_held(now_ms) + self._release_short()

    def _is_end(self, word: str) -> bool:
        if not _END.search(word) or _ELLIPSIS.search(word):
            return False
        return not _DOTTED.match(word) and word.lower().lstrip("\"'“‘([") not in self._abbr

    def _cut_long(self, tokens: list[Token]) -> int:
        """最後のカンマの後ろか、最後の接続詞の前。なければ上限の語数。"""
        limit = self._cfg["max_words"]
        for i in range(limit, 0, -1):
            if tokens[i - 1][0].endswith(",") or tokens[i][0].lower() in _CONJUNCTIONS:
                return i
        return limit

    def _release_held(self, now_ms: float) -> list[Sentence]:
        held, self._held, self._unsure_end = self._held, [], False
        if held and _ELLIPSIS.search(held[-1][0]):
            held[-1] = (_ELLIPSIS.sub("", held[-1][0]), held[-1][1])
            held = [t for t in held if t[0]]
        return self._confirm(held, now_ms) if held else []

    def _release_short(self) -> list[Sentence]:
        short, self._short = self._short, []
        return [self._make(short)] if short else []

    def _confirm(self, tokens: list[Token], now_ms: float) -> list[Sentence]:
        """文が1つ決まった。短ければ次の文を少し待ち、相づちだけなら訳さない印を付ける。"""
        if all(re.sub(r"[^\w']", "", w).lower() in self._filler for w, _ in tokens):
            return [*self._release_short(), self._make(tokens, filler=True)]
        joined = self._short + tokens
        if len(joined) <= self._cfg["short_merge_words"]:
            if not self._short:
                self._short_deadline = now_ms + self._cfg["short_merge_wait_sec"] * 1000
            self._short = joined
            return []
        self._short = []
        return [self._make(joined)]

    @staticmethod
    def _make(tokens: list[Token], filler: bool = False) -> Sentence:
        ids = tuple(dict.fromkeys(s.segment_id for _, s in tokens))
        return Sentence(" ".join(w for w, _ in tokens), ids, tokens[0][1].start_ms, tokens[-1][1].speech_end_ms, filler)
