import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from wer import align, merge_captions, normalize, read_ref, show


@pytest.mark.parametrize("text, expected", [
    ("Hello, World! It's fine.", "hello world it's fine"),
    ("twenty five and 25", "25 and 25"),
    ("in twenty twenty five, in 2025", "in 2025 in 2025"),
    ("nineteen ninety eight", "1998"),
    ("three hundred and fifty people", "350 people"),
    ("one hundred twenty nine dollars, $129", "129 dollars 129 dollars"),
    ("two thousand and five", "2005"),
    ("1,000 and one thousand", "1000 and 1000"),
    ("one two three", "1 2 3"),
    ("version 4.2 is 50% faster", "version 4点2 is 50 percent faster"),
    ("[Music] so (laughs) we go", "so we go"),
    ("salt and five", "salt and 5"),
])
def test_normalize(text, expected):
    assert " ".join(normalize(text)) == expected


def test_captions_are_joined_even_when_revised_and_scrolled():
    assert merge_captions([
        "This",
        "This spring",
        "This spring Stanford recorded every",
        "This spring Stanford recorded everything. That",
        "Stanford recorded everything. That happened in it.",  # 上の行が消えた
        "happened in it. All 18 lectures.",
    ]) == "This spring Stanford recorded everything. That happened in it. All 18 lectures."


def test_align_counts_and_shows_differences():
    pairs = align(normalize("we build a small model today"), normalize("we built a model today now"))
    assert [(r, h) for r, h, _ in pairs if r != h] == [("build", "built"), ("small", ""), ("", "now")]
    assert show(pairs) == ["we [build → built] a small model", "we build a [small → （なし）] model today",
                           "small model today [（なし） → now]"]


def test_words_written_apart_or_together_are_the_same():
    pairs = align(normalize("no sign-up, no waitlist, CS 336 today"), normalize("no signup no wait list CS336 now"))
    assert [(r, h) for r, h, _ in pairs if r != h] == [("today", "now")]
    assert sum(bool(r) for r, _, _ in pairs) == 8


def test_prefix_ignores_the_part_not_played():
    ref = normalize("one is done and the rest was never played")
    assert len(align(ref, normalize("one is done"), prefix=True)) == 3
    assert len(align(ref, normalize("one is done"))) == len(ref)


def test_srt_is_read_without_numbers_and_times(tmp_path):
    f = tmp_path / "a.srt"
    f.write_text("1\n00:00:01,000 --> 00:00:02,000\n<i>Hello</i> there.\n\n2\n00:00:03,000 --> 00:00:04,000\nBye.\n", encoding="utf-8")
    assert normalize(read_ref(f)) == ["hello", "there", "bye"]
