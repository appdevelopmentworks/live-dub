import pytest

from livedub.pipeline.translate import budget_chars, build_messages, clean_output, used_terms

GLOSSARY = [{"en": "token", "ja": "トークン"}, {"en": "fine-tuning", "ja": "ファインチューニング"}]


def test_budget(config):
    llm = config["llm"] | {"ja_chars_per_sec": 6.0}
    assert budget_chars(4.0, 1.25, llm) == 30
    assert budget_chars(4.0, 1.25, llm, summary=True) == 18
    assert budget_chars(0.5, 1.0, llm) == 12


def test_used_terms():
    assert [g["en"] for g in used_terms("Tokens and Fine-tuning.", GLOSSARY)] == ["token", "fine-tuning"]
    assert used_terms("A tokenizer.", GLOSSARY) == []


def test_messages_have_only_needed_blocks(config):
    system, user = build_messages("Hello.", 12, config["llm"], glossary=GLOSSARY)
    assert "です・ます調" in system["content"] and "要点だけ" not in system["content"]
    assert user["content"] == "［訳す文］\nHello."


def test_messages_with_context_and_summary(config):
    pairs = [(f"e{i}", f"j{i}") for i in range(5)]
    system, user = build_messages("One token.", 12, config["llm"], pairs=pairs, glossary=GLOSSARY, summary=True)
    assert "要点だけ" in system["content"]
    assert "e1" not in user["content"] and "EN: e2\nJA: j2" in user["content"]
    assert "token → トークン" in user["content"]


@pytest.mark.parametrize("raw,clean", [
    (" こんにちは。\n", "こんにちは。"), ("「こんにちは。」", "こんにちは。"), ("訳：こんにちは。", "こんにちは。"),
    ("JA: 「こんにちは。」", "こんにちは。"), ("一行目です。\n二行目です。", "一行目です。"),
    ("<think>考え中\n</think>\nこんにちは。", "こんにちは。"), ("<think>終わらない", ""), ("", ""),
    ("「A」と「B」", "「A」と「B」"), ("これは「A」です。", "これは「A」です。")])
def test_clean_output(raw, clean):
    assert clean_output(raw) == clean


def test_budget_is_told_only_when_asked(config):
    config["llm"]["budget_in_prompt"] = True
    system, user = build_messages("Hello.", 12, config["llm"])
    assert user["content"] == "［長さの目安］12字くらい\n\n［訳す文］\nHello."
    assert "目安に近ければ" in system["content"]
