import pytest

from livedub.engines.base import Word
from livedub.pipeline.sentence import SentenceBuilder, Source, find_cut, prompt_tail


@pytest.fixture
def b(config):
    return SentenceBuilder(config["sentence"])


def src(i, start=None, end=None):
    start = i * 3000 if start is None else start
    return Source(i, start, start + 2500 if end is None else end)


def toks(text, s):
    return [(w, s) for w in text.split()]


def texts(sentences):
    return [s.text for s in sentences]


def test_finished_sentences_are_confirmed_and_rest_is_held(b):
    out = b.add(toks("This is the first one. Here is the second one. And then we", src(1)), "silence", 5000)
    assert texts(out) == ["This is the first one.", "Here is the second one."]
    assert b.next_deadline_ms == 7000
    out = b.add(toks("go to the next step.", src(2)), "silence", 6000)
    assert texts(out) == ["And then we go to the next step."]
    assert out[0].segment_ids == (1, 2) and out[0].src_start_ms == 3000 and out[0].src_end_ms == 8500
    assert b.next_deadline_ms is None


@pytest.mark.parametrize("text", [
    "I met Dr. Smith and Mr. Jones today.", "It costs about 3.5 million dollars now.", "We moved to the U.S. last year again.",
    "Use a tool, e.g. a hammer, for this.", "The paper by J. Smith was great.", "Meet at 5 p.m. in the hall."])
def test_abbreviations_and_decimals_do_not_split(b, text):
    assert texts(b.add(toks(text, src(1)), "silence", 0)) == [text]


def test_other_sentence_ends(b):
    assert texts(b.add(toks('What is a token here? He said "this is it now." That is really great!', src(1)), "silence", 0)) == [
        "What is a token here?", 'He said "this is it now."', "That is really great!"]


def test_hold_is_released_after_time(b):
    assert b.add(toks("and this one has no end", src(1)), "silence", 1000) == []
    assert b.tick(2999) == []
    assert texts(b.tick(3000)) == ["and this one has no end"]


def test_hold_is_released_by_a_gap_in_speech(b):
    b.add(toks("and this one has no end", src(1, 0, 1000)), "silence", 1500)
    assert texts(b.add(toks("Now we move to something new.", src(2, 2200, 4000)), "silence", 1600)) == [
        "and this one has no end", "Now we move to something new."]


def test_long_text_is_cut_before_conjunction_or_after_comma(b):
    words = [f"w{i}" for i in range(30)]
    words[20] = "because"
    out = b.add(toks(" ".join(words), src(1)), "silence", 0)
    assert texts(out) == [" ".join(words[:20])]
    assert b.flush(0)[0].text.startswith("because w21")

    words[20], words[22] = "w20", "w22,"
    assert texts(b.add(toks(" ".join(words), src(2)), "silence", 0)) == [" ".join(words[:23])]


def test_long_text_without_any_mark_is_cut_at_limit(b):
    out = b.add(toks(" ".join(["word"] * 60), src(1)), "silence", 0) + b.flush(0)
    assert [len(s.text.split()) for s in out] == [25, 25, 10]


def test_fillers_are_marked(b):
    out = b.add(toks("Okay. Um, right. So we can start the lecture now.", src(1)), "silence", 0)
    assert [(s.text, s.filler) for s in out] == [
        ("Okay.", True), ("Um, right.", True), ("So we can start the lecture now.", False)]


def test_short_sentence_joins_the_next(b):
    assert texts(b.add(toks("Look here. This is the important part.", src(1)), "silence", 0)) == [
        "Look here. This is the important part."]
    assert b.add(toks("Watch this.", src(2)), "silence", 1000) == []
    assert b.next_deadline_ms == 1800
    assert texts(b.add(toks("It goes down very fast.", src(3)), "silence", 1700)) == ["Watch this. It goes down very fast."]


def test_short_sentence_waits_only_a_little(b):
    b.add(toks("Watch this.", src(1)), "silence", 1000)
    assert b.tick(1799) == []
    assert texts(b.tick(1800)) == ["Watch this."]


def test_period_at_forced_cut_is_checked_with_the_next_word(b):
    assert b.add(toks("We train the model with a lot.", src(1)), "max_len", 0) == []
    assert texts(b.add(toks("of data every day.", src(2)), "silence", 500)) == ["We train the model with a lot of data every day."]
    assert b.add(toks("We train the model every day.", src(3)), "max_len", 1000) == []
    assert texts(b.add(toks("Then we test the model.", src(4)), "silence", 1500)) == [
        "We train the model every day.", "Then we test the model."]


def test_ellipsis_is_not_an_end(b):
    assert b.add(toks("The first lecture has over...", src(1)), "silence", 0) == []
    assert texts(b.add(toks("a million views.", src(2)), "silence", 500)) == ["The first lecture has over a million views."]
    b.add(toks("and it goes on...", src(3)), "silence", 1000)
    assert texts(b.flush(1000)) == ["and it goes on"]


def test_flush_and_empty(b):
    assert b.flush(0) == [] and b.add(toks("  ", src(1)), "silence", 0) == []
    b.add(toks("Look here. and then", src(1)), "silence", 0)
    assert texts(b.flush(0)) == ["Look here. and then"]


def words(text, sec=0.3):
    return [Word(w, i * sec, (i + 1) * sec) for i, w in enumerate(text.split())]


@pytest.mark.parametrize("text, expected", [
    ("This one is done. Then we go", (4 * 0.3, 5 * 0.3, "sentence")),
    ("One is done. Two is done. Then we", (6 * 0.3, 7 * 0.3, "sentence")),  # いちばん後ろの文末
    ("This one is done. Then", None),  # あとに続く語がまだ足りない
    ("This one is done. then we go", None),  # 小文字で続くなら、文末ではない
    ("We met Dr. Smith today and", None),
    ("It was short, so we go", None),  # まだ短いので、カンマでは切らない
    ("a " * 14 + "and then it stops, so we go", (18 * 0.3, 19 * 0.3, "clause")),
])
def test_find_cut(config, text, expected):
    got = find_cut(words(text), config["asr"], config["sentence"]["abbreviations"])
    assert got == (None if expected is None else (*map(pytest.approx, expected[:2]), expected[2]))


def test_early_cut_ends_the_sentence_even_without_a_period(b):
    assert texts(b.add(toks("We go to the next step", src(1)), "sentence", 0)) == ["We go to the next step"]
    assert texts(b.add(toks("because it is a long one,", src(2)), "clause", 0)) == ["because it is a long one,"]
    assert b.next_deadline_ms is None


@pytest.mark.parametrize("text, expected", [
    ("We build it. and then we go on", "We build it. and then we go on"),
    ("and then we go on to build it", ""),  # 句読点のない文を手本にすると、次もその次も句読点なしになる
    ("We met Dr. Smith and we go on", ""),
    ("", ""),
])
def test_prompt_tail_needs_a_sentence_end(config, text, expected):
    assert prompt_tail(text, 200, config["sentence"]["abbreviations"]) == expected


def test_prompt_tail_looks_only_at_the_last_part(config):
    text = "This one is done. " + "and we go on " * 20
    assert prompt_tail(text, 200, config["sentence"]["abbreviations"]) == ""
    assert prompt_tail("x" * 300 + " It is done.", 20, config["sentence"]["abbreviations"]) == "xxxxxxxx It is done."
