import pytest

from livedub.pipeline.lag import SECTIONS, lag_sec, percentile, sections_sec, summarize


def row(src_end=1000, step=100, **kw):
    cols = ["src_end_ms", *(b for _, _, b in SECTIONS)]
    return {c: src_end + i * step for i, c in enumerate(cols)} | {"src_start_ms": src_end - 1000} | {"mode": "full", "level": 0} | kw


def test_sections_add_up_to_lag():
    r = row(step=123)
    assert sum(sections_sec(r).values()) == pytest.approx(lag_sec(r)) == pytest.approx(9 * 0.123)


def test_unspoken_rows_have_no_lag():
    r = row(play_start_ms=None, mode="skipped")
    assert lag_sec(r) is None and sections_sec(r) is None
    s = summarize([r])
    assert s["lag"] is None and s["modes"] == {"skipped": 1}


def test_summary():
    rows = [row(i * 10_000, 100 if i < 40 else 200, level=i % 2) for i in range(80)]
    s = summarize([*rows, row(play_start_ms=None, mode="skipped", level=3)])
    assert s["count"] == 81 and s["spoken"] == 80
    assert (s["first"], s["last"]) == (pytest.approx(0.9), pytest.approx(1.8))
    assert not s["edges_overlap"] and s["lag"]["max"] == pytest.approx(1.8)
    assert s["levels"][0] == pytest.approx(40 / 81)


def test_time_from_the_start_of_the_sentence():
    s = summarize([row(src_start_ms=-4000), row(play_start_ms=None, mode="skipped")])
    assert s["from_start"]["median"] == pytest.approx(5.9)


def test_percentile():
    assert percentile([3, 1, 2], 0.5) == 2 and percentile([1, 2, 3], 0.9) == pytest.approx(2.8) and percentile([5], 0.9) == 5
