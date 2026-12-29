import numpy as np
import pytest

from livedub.bench import SENTENCES_EN, SENTENCES_JA, cut_chunks, read_sentences, summarize, table
from livedub.engines.base import EngineError
from livedub.sources.file import read_audio


def test_summarize():
    assert summarize([3, 1, 2]) == {"median": 2, "p90": pytest.approx(2.8), "max": 3, "n": 3}
    with pytest.raises(EngineError):
        summarize([])


def test_cut_chunks_is_even_and_skips_silence():
    audio = np.concatenate([np.zeros(16000 * 5), np.full(16000 * 5, 0.1)]).astype(np.float32)
    chunks = cut_chunks(audio, 1, 10, -45.0)
    assert [len(c) for c in chunks] == [16000] * 5
    assert cut_chunks(audio, 11, 10, -45.0) == []


def test_table():
    assert table(["a", "b"], [["x", 1.234]]) == "| a | b |\n| --- | --- |\n| x | 1.23 |"


def test_bench_sentences():
    en, ja = read_sentences(SENTENCES_EN), read_sentences(SENTENCES_JA)
    assert len(set(en)) == len(set(ja)) == 50
    assert all(20 <= len(s) <= 40 for s in ja), [s for s in ja if not 20 <= len(s) <= 40]


def test_missing_files(tmp_path):
    with pytest.raises(EngineError):
        read_sentences(tmp_path / "none.txt")
    with pytest.raises(EngineError):
        read_audio(tmp_path / "none.wav")
