import numpy as np
import pytest

from livedub.pipeline.segmenter import FRAME_SAMPLES, Segmenter


def feed(seg, probs, start=0):
    """枠ごとに違う値の音を渡し、どの枠が入ったかを後で確かめられるようにする。"""
    out = []
    for i, p in enumerate(probs, start):
        out += seg.push(np.full(FRAME_SAMPLES, i, np.float32), p)
    return out


def frames_of(segment):
    return [int(x) for x in segment.audio[::FRAME_SAMPLES]]


@pytest.fixture
def seg(config):
    return Segmenter(config["vad"])  # 始まり 3 枠、無音 16 枠、余白 6 枠、最短 12 枠、最長 250 枠


def test_silence_cuts_with_padding(seg):
    out = feed(seg, [0] * 20 + [1] * 50 + [0] * 16)
    assert [s.cut_reason for s in out] == ["silence"]
    assert frames_of(out[0]) == list(range(14, 76))
    assert (out[0].start_ms, out[0].speech_end_ms, out[0].end_ms) == (14 * 32, 70 * 32, 76 * 32)
    assert not seg.speaking


def test_short_pause_does_not_cut(seg):
    assert feed(seg, [1] * 30 + [0] * 15 + [1] * 30) == []
    assert seg.speaking and len(seg.current()[1]) == 75 * FRAME_SAMPLES


def test_clicks_and_short_sounds_are_dropped(seg):
    assert feed(seg, [0] * 10 + [1] * 2 + [0] * 30) == []  # 3枠続かない
    assert feed(seg, [1] * 8 + [0] * 16) == []  # 300ms より短い
    assert len(feed(seg, [1] * 10 + [0] * 16)) == 1  # 「Free.」のような一言は残す


def test_segments_do_not_share_audio(seg):
    out = feed(seg, [1] * 20 + [0] * 16 + [1] * 20 + [0] * 16)
    used = [f for s in out for f in frames_of(s)]
    assert len(out) == 2 and len(used) == len(set(used))


def test_max_len_cuts_at_the_quietest_frame(seg):
    probs = [1.0] * 260
    probs[215] = 0.6  # 探す範囲（最後の 62 枠）の中でいちばん低い
    probs[100] = 0.55  # 範囲の外
    out = feed(seg, probs)
    assert [s.cut_reason for s in out] == ["max_len"]
    assert frames_of(out[0])[-1] == 215 and out[0].speech_end_ms == 216 * 32
    rest = seg.flush()[0]
    assert frames_of(rest)[0] == 216 and rest.cut_reason == "flush"


def test_short_rest_after_force_cut_is_kept(seg):
    out = feed(seg, [1.0] * 249 + [0.9] + [1.0] * 5 + [0] * 16)
    assert [s.cut_reason for s in out] == ["max_len", "silence"]
    assert out[1].speech_end_ms == 255 * 32


def test_flush(seg):
    assert seg.flush() == []
    feed(seg, [1] * 20)
    assert [s.cut_reason for s in seg.flush()] == ["flush"]
    assert seg.flush() == []


def test_long_continuous_speech_never_exceeds_max(seg):
    rng = np.random.default_rng(0)
    out = feed(seg, rng.uniform(0.6, 1.0, 2000)) + seg.flush()
    assert max(len(s.audio) for s in out) <= 256 * FRAME_SAMPLES
    assert [f for s in out for f in frames_of(s)] == list(range(2000))  # 欠けも重なりもない


def test_cut_at_uses_the_quietest_frame_nearby_and_keeps_the_rest(seg):
    probs = [1.0] * 100
    probs[52] = 0.3  # 切りたい所（50）の近く
    probs[60] = 0.1  # もっと静かだが、近くに途切れがあるので選ばない
    assert feed(seg, probs) == []
    out = seg.cut_at(50 * 32, 65 * 32, "sentence")
    assert [s.cut_reason for s in out] == ["sentence"] and frames_of(out[0]) == list(range(53))
    assert seg.speaking and seg.current()[0] == 53 * 32
    assert seg.cut_at(50 * 32, 65 * 32, "sentence") == []  # もう区切ったあと
    assert frames_of(seg.flush()[0])[0] == 53


def test_cut_at_looks_further_when_the_word_time_was_too_early(seg):
    """「2025.」のような数字は、語の終わりの時刻が実際より 0.3〜0.5 秒早い。"""
    probs = [1.0] * 100
    probs[60] = 0.3
    feed(seg, probs)
    assert frames_of(seg.cut_at(50 * 32, 65 * 32, "sentence")[0]) == list(range(61))


def test_cut_at_never_cuts_through_a_voice(seg):
    """声の途中で切ると「2025」が「2020」になる。途切れがなければ切らずに待つ。"""
    probs = [1.0] * 100
    probs[80] = 0.1  # 次の語の終わり（65）より後
    feed(seg, probs)
    assert seg.cut_at(50 * 32, 65 * 32, "sentence") == []
    assert seg.current()[0] == 0


def test_cut_at_does_nothing_when_not_speaking(seg):
    feed(seg, [0] * 100)
    assert seg.cut_at(50 * 32, 65 * 32, "sentence") == []
