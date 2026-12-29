"""翻訳のプロンプト（docs/pipeline.md §6.2、§6.3）。純粋な関数だけを置く。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

SYSTEM = """\
あなたは英語から日本語への同時通訳者です。聞き手は日本語の音声で内容を理解します。
- 入力の英語の1文を、自然な日本語の話し言葉に訳してください。{style}。
- 耳で聞いて分かる短い文にします。言いよどみ、言い直し、「you know」などの口癖は訳しません。
- 意味は落とさず、固有名詞と数字は正確に残します。
- 用語集にある語は、必ず用語集の訳を使います。
- 訳だけを1行で出力します。説明、引用符、「訳：」などの前置きは付けません。
{length}"""

# 「N字以内」と頼むと、モデルが1文字ずつ数えて考え込み、訳が空になることがある（docs/measurements.md）
LENGTH = "- 訳は、できるだけ短い言い方にします。字数は数えません。"
LENGTH_WITH_BUDGET = "- 長さは目安に近ければ十分です。字数は数えず、最初に浮かんだ短い言い方で答えます。"

SUMMARY = "\n- 今は遅れが出ているので、要点だけを短く訳してください（細部は省いてかまいません）。"

STYLES = {"desu_masu": "です・ます調", "da_dearu": "だ・である調"}


def budget_chars(audio_sec: float, speed: float, llm: dict[str, Any], summary: bool = False) -> int:
    """目安の字数。"""
    n = audio_sec * llm["ja_chars_per_sec"] * speed * (llm["summary_budget_ratio"] if summary else 1)
    return max(llm["min_budget_chars"], round(n))


def used_terms(text: str, glossary: Sequence[dict[str, str]]) -> list[dict[str, str]]:
    """文に出てきた語だけを選ぶ（単語の途中には当てない。複数形の s は許す）。"""
    return [g for g in glossary if re.search(rf"(?<!\w){re.escape(g['en'])}s?(?!\w)", text, re.IGNORECASE)]


def build_messages(text: str, budget: int, llm: dict[str, Any], *,
                   pairs: Sequence[tuple[str, str]] = (), glossary: Sequence[dict[str, str]] = (),
                   summary: bool = False) -> list[dict[str, str]]:
    blocks = []
    recent = pairs[-llm["context_pairs"]:] if llm["context_pairs"] else []
    if recent:
        blocks.append("［直前の流れ（参考。訳さない）］\n" + "\n".join(f"EN: {en}\nJA: {ja}" for en, ja in recent))
    terms = used_terms(text, glossary)
    if terms:
        blocks.append("［用語集（この文に出てくる語だけ）］\n" + "\n".join(f"{g['en']} → {g['ja']}" for g in terms))
    if llm["budget_in_prompt"]:
        blocks.append(f"［長さの目安］{budget}字くらい")
    blocks.append(f"［訳す文］\n{text}")
    system = SYSTEM.format(style=STYLES[llm["style"]], length=LENGTH_WITH_BUDGET if llm["budget_in_prompt"] else LENGTH)
    return [{"role": "system", "content": system + (SUMMARY if summary else "")},
            {"role": "user", "content": "\n\n".join(blocks)}]


_PREFIX = re.compile(r"^(訳|翻訳|日本語訳|JA|Japanese)\s*[:：]\s*", re.IGNORECASE)
_QUOTES = {"「": "」", "『": "』", '"': '"', "“": "”", "'": "'"}


def clean_output(text: str) -> str:
    """訳だけを1行にする。考えた跡、前置き、全体を囲む引用符、2行目以降を取り除く。"""
    text = re.sub(r"<think>.*?(</think>|$)", "", text, flags=re.DOTALL)
    text = next((line.strip() for line in text.splitlines() if line.strip()), "")
    text = _PREFIX.sub("", text).strip()
    # 途中にも同じ記号があるとき（「A」と「B」）は、囲みではないので残す
    if len(text) >= 2 and _QUOTES.get(text[0]) == text[-1] and not any(c in text[1:-1] for c in (text[0], text[-1])):
        text = text[1:-1].strip()
    return text
