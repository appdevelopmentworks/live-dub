import threading
import time

import numpy as np
import pytest

from livedub.clock import Clock
from livedub.sources.live import HEADER, SILENT, STALLED, LiveSource, decode

CFG = {"frame_ms": 20, "stall_after_sec": 5, "silent_after_sec": 1, "resync_ms": 60}


def message(time_us, samples):
    return np.array([(time_us, 1.0)], HEADER).tobytes() + np.asarray(samples, "<f4").tobytes()


def test_decode_matches_the_rust_layout():
    # capture/mod.rs の message_layout_matches_engine と同じバイト列
    raw = bytes([2, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x3F, 0, 0, 0x80, 0x3F, 0, 0, 0x80, 0xBF])
    t, samples = decode(raw)
    assert t == 0x0102 and samples.tolist() == [1.0, -1.0]
    assert raw == np.array([(0x0102, 0.5)], HEADER).tobytes() + np.array([1, -1], "<f4").tobytes()


@pytest.fixture
def live():
    notes = []
    source = LiveSource("process_include", "chrome.exe", CFG, lambda ok, m: notes.append((ok, m)))
    source.notes = notes
    return source


def run(source, clock, blocks):
    """blocks は (録った時刻（秒）, 長さ（秒）, 値)。流れた音を全部つなげて返す。"""
    frames = source.frames(clock)
    out = []
    t = threading.Thread(target=lambda: out.extend(frames))
    t.start()
    while not source._running:
        time.sleep(0.001)
    for at, sec, value in blocks:
        source.feed(round((clock._zero + at) * 1e6), np.full(round(sec * 16000), value, np.float32))
    source._queue.put(None)
    t.join(5)
    return np.concatenate(out) if out else np.zeros(0)


def test_position_of_the_sound_is_its_time(live):
    out = run(live, Clock(), [(0.5, 0.02, 0.1), (0.52, 0.02, 0.2)])
    assert len(out) == pytest.approx(16000 * 0.54, abs=2)
    assert out[:7990].max() == 0 and out[8010] == np.float32(0.1) and out[8340] == np.float32(0.2)


def test_gap_is_filled_and_small_jitter_is_left_alone(live):
    out = run(live, Clock(), [(0, 0.02, 0.1), (0.03, 0.02, 0.1), (2.0, 0.02, 0.2)])
    assert np.count_nonzero(out == np.float32(0.1)) == pytest.approx(640, abs=2)
    first = np.flatnonzero(out == np.float32(0.2))[0]
    assert first == pytest.approx(32000, abs=2)


def test_too_much_sound_is_dropped(live):
    # 時計は 1 秒しか進んでいないのに、1.2 秒分の音が届いた
    out = run(live, Clock(), [(i * 0.1, 0.12, 0.1) for i in range(10)])
    assert 16000 <= len(out) <= 16000 * 1.08


def test_sound_before_the_start_is_not_used(live):
    live.feed(0, np.ones(320, np.float32))  # 準備中
    out = run(live, Clock(), [(-1.0, 0.02, 0.3), (-0.01, 0.02, 0.1)])
    assert len(out) == pytest.approx(160, abs=2) and 0.3 not in out


def test_tells_silence_and_recovery(live):
    run(live, Clock(), [(i * 0.5, 0.5, 0.0) for i in range(4)] + [(2.0, 0.5, 0.1)])
    assert live.notes == [(False, SILENT), (True, "")]


def test_tells_when_nothing_arrives(live):
    clock = Clock(50)
    t = threading.Thread(target=lambda: list(live.frames(clock)))
    t.start()
    time.sleep(0.4)
    live.stop()
    t.join(5)
    assert live.notes == [(False, STALLED)] and not t.is_alive()


def test_only_one_sender(live):
    assert live.attach() and not live.attach()
    live.stop()
    assert not LiveSource.attach(live)
