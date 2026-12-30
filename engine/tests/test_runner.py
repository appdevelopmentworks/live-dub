"""偽物のエンジンで、音の入力から再生までを通す。時計を速く回して短い時間で終わらせる。"""

import threading
from dataclasses import replace

import numpy as np
import pytest

from livedub.clock import Clock
from livedub.engines import Engines
from livedub.engines.base import EngineError, EngineUnavailable
from livedub.engines.fake import FakeAsr, FakeLlm, FakeTts
from livedub.pipeline.lag import lag_sec, sections_sec
from livedub.pipeline.runner import Session
from livedub.playback import MutePlayer
from livedub.report import report
from livedub.sources.file import FileSource
from livedub.store import Store

SCALE = 20


def speech(*parts):
    """(声の秒, 無音の秒) を並べた音。声の代わりに一定の大きさの音を使う。"""
    return np.concatenate([np.concatenate([np.full(int(v * 16000), 0.1), np.zeros(int(s * 16000))])
                           for v, s in parts]).astype(np.float32)


class World:
    def __init__(self, config, tmp_path):
        self.config, self.clock, self.events = config, Clock(SCALE), []
        sleep = self.clock.sleep
        self.asr = FakeAsr(0.2, [f"This is sentence number {i} of the talk." for i in range(100)], sleep)
        self.llm, self.tts = FakeLlm(0.5, sleep=sleep), FakeTts(0.3, sleep=sleep)
        self.store = Store(tmp_path / "t.sqlite")
        self.player = MutePlayer(self.clock)
        self.on_event = lambda e: None

    def emit(self, event):
        self.events.append(event)
        self.on_event(event)

    def run(self, audio, prepare=True):
        self.session = Session(self.config, Engines(self.asr, self.llm, self.tts), FileSource(audio, "t.wav", 20),
                               lambda f: float(np.abs(f).max() > 0.01), self.player, self.store, self.clock, self.emit)
        if prepare:
            self.session.prepare()
        done = []
        t = threading.Thread(target=lambda: done.append(self.session.run()), daemon=True)
        t.start()
        t.join(20)
        assert not t.is_alive(), "終わらない"
        self.rows = self.store.utterances(self.session.id)
        return self.rows

    def of(self, kind):
        return [e for e in self.events if e["type"] == kind]


@pytest.fixture
def world(config, tmp_path):
    config["asr"]["partial_enabled"] = False
    w = World(config, tmp_path)
    yield w
    w.store.close()


def test_every_sentence_gets_every_time(world):
    rows = world.run(speech(*[(2, 1)] * 5))
    assert [r["mode"] for r in rows] == ["full"] * 5
    for r in rows:
        assert all(r[c] is not None for c in r), r
        assert sum(sections_sec(r).values()) == pytest.approx(lag_sec(r))
        # 0.5（無音）+ 0.2 + 0.5 + 0.3 + 時計を速めた分のぶれ
        assert 1.4 < lag_sec(r) < 2.6
    assert [r["src_text"] for r in rows] == world.asr.texts[:5]
    assert [r["play_start_ms"] for r in rows] == sorted(r["play_start_ms"] for r in rows)
    assert len(world.of("source")) == len(world.of("translation")) == len(world.of("lag")) == 5
    text = report(world.store)
    assert "通常 5" in text and "再生の待ち" in text


def test_context_and_prompt_are_passed_on(world):
    world.run(speech((2, 1), (2, 1)))
    user = world.llm.messages[-1][1]["content"]
    assert "EN: This is sentence number 0 of the talk.\nJA: これはテストです。" in user
    assert world.asr.prompts[0].startswith("attention, fine-tuning")
    assert "number 0" in world.asr.prompts[1]


def test_slow_reading_goes_through_all_levels_and_recovers(world):
    world.tts.chars_per_sec = 1.6  # 9 字の訳を読むのに 4 秒前後かかる
    rows = world.run(speech(*[(1.5, 0.6)] * 20, *[(1.5, 14)] * 6))
    levels = [r["level"] for r in rows]
    assert {1, 2, 3} <= set(levels)
    assert levels.index(1) < levels.index(2) < levels.index(3)
    modes = {r["mode"] for r in rows}
    assert {"full", "summary", "skipped"} <= modes
    assert levels[-1] < 3 and rows[-1]["mode"] != "skipped"
    assert max(lag_sec(r) for r in rows if lag_sec(r)) < 16  # 遅れが際限なく伸びない


def test_llm_outage_keeps_subtitles_and_recovers(world):
    world.config["session"]["retry_sec"] = 4
    seen = []

    def on_event(e):
        if e["type"] == "source":
            seen.append(e)
            world.llm.error = EngineUnavailable("Ollama につながりません") if 2 <= len(seen) <= 3 else None
    world.on_event = on_event
    rows = world.run(speech(*[(2, 1)] * 7))
    assert len(rows) == 7
    modes = [r["mode"] for r in rows]
    assert modes[0] == "full" and modes[1] == "untranslated" and modes[-1] == "full"
    assert [e["ok"] for e in world.of("status")] == [False, True]


def test_tts_down_from_the_start_shows_translation_only(world):
    world.tts.error = EngineUnavailable("AivisSpeech につながりません")
    rows = world.run(speech(*[(2, 1)] * 3))
    assert [r["mode"] for r in rows] == ["unspoken"] * 3 and all(r["ja_text"] for r in rows)
    assert "読み上げた文がない" in report(world.store)


def test_one_failed_translation_does_not_stop_the_rest(world):
    world.llm.text = "「」"
    rows = world.run(speech((2, 1), (2, 1)))
    assert [r["mode"] for r in rows] == ["untranslated"] * 2
    world.llm.error = EngineError("時間切れ")
    assert [r["mode"] for r in world.run(speech((2, 1), (2, 1)))] == ["untranslated"] * 2


def test_asr_not_available_is_an_error_at_prepare(world):
    def load():
        raise EngineError("モデルがありません")
    world.asr.load = load
    with pytest.raises(EngineError):
        world.run(speech((2, 1)))


def test_dropped_segments_do_not_become_sentences(world):
    world.asr.texts = ["Thank you for watching."]
    assert world.run(speech((1, 1))) == []
    s = world.store.segments(world.session.id)
    assert [(x["dropped"], x["drop_reason"]) for x in s] == [(1, "phrase")]


def test_stop_keeps_text_and_skips_reading(world):
    def on_event(e):
        if e["type"] == "speaking" and e["event"] == "start":
            threading.Thread(target=world.session.stop).start()
    world.on_event = on_event
    rows = world.run(speech(*[(2, 1)] * 50))
    assert 1 <= len(rows) < 10
    assert all(r["ja_text"] for r in rows) and rows[-1]["mode"] == "skipped"
    assert world.store.session()["ended_at"]


def test_pause_holds_reading_and_skips_old_sentences_after_resume(world):
    paused_at = []

    def on_event(e):
        if e["type"] == "source" and e["id"] == 2:
            world.session.pause()
            paused_at.append(world.clock.now_ms())
        if e["type"] == "source" and e["id"] == 9:
            world.session.resume()
            paused_at.append(world.clock.now_ms())
    world.on_event = on_event
    rows = world.run(speech(*[(2, 1)] * 12))
    starts = [r["play_start_ms"] for r in rows if r["play_start_ms"]]
    assert not [s for s in starts if paused_at[0] + 100 < s < paused_at[1] - 100]
    assert "skipped" in {r["mode"] for r in rows} and rows[-1]["mode"] != "skipped"


def test_voice_and_speed_change_while_running(world):
    before = world.config["tts"]["base_speed"]

    def on_event(e):
        if e["type"] == "source" and e["id"] == 3:
            world.session.change_tts({"speaker_name": "別人", "style_name": "ノーマル", "base_speed": 1.0})
    world.on_event = on_event
    rows = world.run(speech(*[(2, 1)] * 6))
    assert [(r["speed"], style) for r, (_, style, _) in zip(rows, world.tts.asked[1:])] == [(before, 1)] * 2 + [(1.0, 3)] * 4


def test_broken_stage_stops_the_session_with_an_error(world):
    world.session = None
    s = Session(world.config, Engines(world.asr, world.llm, world.tts), FileSource(speech((2, 1)), "t", 20),
                lambda f: 1 / 0, world.player, world.store, world.clock, world.emit)
    with pytest.raises(ZeroDivisionError):
        s.run()
    assert "listen" in world.of("error")[0]["message"]


def test_partial_subtitles(world):
    world.config["asr"]["partial_enabled"] = True
    rows = world.run(speech((5, 1), (3, 1)))
    assert len(rows) == 2 and 3 <= len(world.of("partial")) <= 12


@pytest.mark.parametrize("early", [True, False])
def test_sentence_is_cut_while_still_speaking(world, early):
    """0.1 秒ずつしか途切れなくても、文の終わりが見えたら 8 秒待たずに切って訳す。"""
    world.config["asr"]["early_cut"] = early
    world.asr.texts = ["The first one ends right here. Then the second one goes on"]
    rows = world.run(speech(*[(0.4, 0.1)] * 13, (0.5, 1)))
    segments = world.store.segments(world.session.id)
    assert (segments[0]["cut_reason"] == "sentence") is early
    assert (segments[0]["cut_ms"] < 5000) is early
    assert all(a["audio_end_ms"] == b["audio_start_ms"] for a, b in zip(segments, segments[1:]))  # 音を落とさない
    assert rows[0]["src_text"] == "The first one ends right here."


def test_words_without_times_use_the_segment_times(world):
    plain = world.asr.transcribe
    world.asr.transcribe = lambda *a, **k: replace(plain(*a, **k), words=())
    rows = world.run(speech((2, 1)))
    assert [r["src_text"] for r in rows] == world.asr.texts[:1] and 1900 < rows[0]["src_end_ms"] < 2100


def test_player_failing_in_the_middle_still_reports_the_end(world):
    """終わりを知らせないと、下げた元の音が戻らない。"""
    def play(sound, on_start):
        on_start(world.clock.now_ms())
        raise EngineError("音の出力先が使えなくなりました")
    world.player.play = play
    world.run(speech((2, 1)))
    assert [e["event"] for e in world.of("speaking")] == ["start", "end"]
