"""読み上げ音声の保存と、1本の WAV への書き出し（docs/pipeline.md §8.3）。"""

import io
import sys
import threading
import time
import wave

import numpy as np
import pytest

from livedub import main as main_module
from livedub.engines.base import TtsResult
from livedub.exports import ExportError, downloads_dir
from livedub.recording import VoiceRecorder, export_voice, session_dir
from livedub.store import Store, Utterance
from test_api import UI, client, wait_for  # noqa: F401
from test_runner import speech, world  # noqa: F401

REAL_DOWNLOADS = downloads_dir  # conftest が差し替える前のもの
RATE = 1000  # 1ms = 1サンプル


def tone(ms, value, rate=RATE):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", ""))
        w.writeframes(np.full(ms * rate // 1000, value, "<i2").tobytes())
    return buf.getvalue()


def read(path):
    with wave.open(str(path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), "<i2")


@pytest.fixture
def saved(config, tmp_path):
    """(再生の始まり, 終わり, 音の長さ, 値) を並べたセッションを作る。長さが None なら、ファイルがない。"""
    config["app"]["data_dir"] = str(tmp_path)
    store = Store(tmp_path / "livedub.sqlite")

    def make(*items, rate=RATE):
        sid = store.start_session("file", "t", config.data)
        folder = session_dir(config, sid) / "tts"
        folder.mkdir(parents=True)
        from livedub.store import SegmentRow
        seg = SegmentRow(sid, 0, 0, 0, 0, "end")
        store.save(seg)
        for start, end, ms, value in items:
            u = Utterance(sid, [seg.id], play_start_ms=start, play_end_ms=end)
            store.save(u)
            if ms is not None:
                (folder / f"{u.id:06d}.wav").write_bytes(tone(ms, value, rate))
        return sid
    yield config, store, make
    store.close()


def test_sentences_are_placed_at_the_time_they_were_played(saved, downloads):
    config, store, make = saved
    sid = make((100, 300, 200, 1), (None, None, 200, 2), (500, 600, 100, 3))  # 2つ目は飛ばした文
    r = export_voice(config, store, sid)
    x = read(r.path)
    assert (r.sentences, r.missing, r.sec, len(x)) == (2, 0, 0.6, 600)
    assert not x[:100].any() and (x[100:300] == 1).all() and not x[300:500].any() and (x[500:] == 3).all()
    started = store.session(sid)["started_at"]  # 例 2026-12-29T23:00:19+09:00
    assert r.path == downloads / f"LiveDub_{started[:10]}_{started[11:13]}{started[14:16]}_{sid}.wav"
    assert list(downloads.iterdir()) == [r.path]  # 書きかけを残さない


def test_the_folder_can_be_chosen(saved, downloads, tmp_path):
    config, store, make = saved
    sid = make((0, 100, 100, 1))
    config["export"]["dir"] = str(tmp_path)
    assert export_voice(config, store, sid).path.parent == tmp_path
    config["export"]["dir"] = str(tmp_path / "外した USB")
    with pytest.raises(ExportError, match="フォルダーがありません"):  # 黙って別の場所に書かない
        export_voice(config, store, sid)
    assert not list(downloads.iterdir())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows だけ")
def test_windows_tells_where_downloads_is():
    assert REAL_DOWNLOADS().is_absolute() and REAL_DOWNLOADS().is_dir()


def test_a_sentence_stopped_halfway_is_cut_but_jitter_is_not(saved):
    config, store, make = saved
    x = read(export_voice(config, store, make((0, 400, 1000, 1), (1000, 1190, 200, 2))).path)
    assert (x[:400] == 1).all() and not x[400:1000].any()
    assert (x[1000:1200] == 2).all() and len(x) == 1200  # 10ms のぶれでは、言い終わりを切らない


def test_a_late_sentence_never_overwrites_the_previous_one(saved):
    config, store, make = saved
    x = read(export_voice(config, store, make((0, 195, 200, 1), (195, 295, 100, 2))).path)
    assert (x[:200] == 1).all() and (x[200:] == 2).all() and len(x) == 300


def test_missing_or_broken_files_become_silence_and_are_counted(saved):
    config, store, make = saved
    sid = make((0, 100, None, 0), (100, 200, 100, 2), (200, 300, 100, 3))
    last = sorted((session_dir(config, sid) / "tts").iterdir())[-1]
    last.write_bytes(b"RIFF")
    r = export_voice(config, store, sid)
    assert (r.sentences, r.missing) == (1, 2) and not read(r.path)[:100].any()


def test_nothing_to_export(saved):
    config, store, make = saved
    broken = make((0, 100, 100, 1))
    next((session_dir(config, broken) / "tts").iterdir()).write_bytes(b"RIFF")
    for sid in (broken, make((0, 100, None, 0)), 999, None):
        with pytest.raises(ExportError, match="ありません"):
            export_voice(config, store, sid)


def test_different_formats_are_refused(saved, downloads):
    config, store, make = saved
    sid = make((0, 100, 100, 1), (200, 300, 100, 1))
    first = sorted((session_dir(config, sid) / "tts").iterdir())[0]
    first.write_bytes(tone(100, 1, 2000))
    with pytest.raises(ExportError, match="形式"):
        export_voice(config, store, sid)
    assert not list(downloads.iterdir())


def test_adding_does_not_wait_for_the_disk(tmp_path, monkeypatch):
    gate = threading.Event()
    real = type(tmp_path).write_bytes
    monkeypatch.setattr(type(tmp_path), "write_bytes", lambda self, b: gate.wait(5) and real(self, b))
    r = VoiceRecorder(tmp_path / "a" / "tts", pytest.fail)
    start = time.perf_counter()
    for i in range(20):
        r.add(i, b"x")
    assert time.perf_counter() - start < 0.1 and r.saved == 0
    gate.set()
    r.close()
    assert r.saved == 20 and len(list((tmp_path / "a" / "tts").iterdir())) == 20


def test_session_saves_only_what_was_played(world, tmp_path):  # noqa: F811
    world.config["app"]["data_dir"] = str(tmp_path)
    world.config["voice"]["save"] = True
    world.tts.chars_per_sec = 1.6  # 遅れて、飛ばす文が出る
    rows = world.run(speech(*[(1.5, 0.6)] * 20))
    played = {f"{r['id']:06d}.wav" for r in rows if r["play_start_ms"] is not None}
    assert {"skipped"} < {r["mode"] for r in rows}
    assert {p.name for p in (tmp_path / "sessions" / str(world.session.id) / "tts").iterdir()} == played
    assert world.session.saved_voices == len(played)
    r = export_voice(world.config, world.store, world.session.id)
    assert r.sentences == len(played) and r.sec == pytest.approx(max(x["play_end_ms"] or 0 for x in rows) / 1000, abs=0.3)


def test_nothing_is_saved_unless_turned_on(world, tmp_path):  # noqa: F811
    world.config["app"]["data_dir"] = str(tmp_path)
    world.run(speech((2, 1)))
    assert world.session.saved_voices == 0 and not (tmp_path / "sessions").exists()


def test_failing_to_save_is_told_once_and_reading_goes_on(world, tmp_path):  # noqa: F811
    world.config["app"]["data_dir"] = str(tmp_path)
    world.config["voice"]["save"] = True
    (tmp_path / "sessions").write_text("フォルダを作れない")
    rows = world.run(speech(*[(2, 1)] * 4))
    assert [r["mode"] for r in rows] == ["full"] * 4 and all(r["play_end_ms"] for r in rows)
    assert ["保存できません" in e["message"] for e in world.of("error")] == [True]


def test_export_from_the_screen(client, downloads):  # noqa: F811
    assert client.put("/api/settings", json={"voice.save": True}).json()["voice.save"] is True
    with client.websocket_connect("ws://127.0.0.1/ws/events", headers=UI) as ws:
        client.post("/api/session/start", json={"file": str(client.file), "mute": True})
        sid = wait_for(ws, lambda e: e.get("state") == "running")["id"]
        wait_for(ws, lambda e: e["type"] == "speaking" and e["event"] == "end")
        assert client.post(f"/api/sessions/{sid}/voice").status_code == 409  # 動いている間は、まだそろっていない
        client.post("/api/session/stop")
        voice = wait_for(ws, lambda e: e["type"] == "voice")
        assert voice["session"] == sid and voice["count"] >= 1
        wait_for(ws, lambda e: e.get("state") == "stopped" and "id" not in e)
    r = client.post(f"/api/sessions/{sid}/voice").json()
    assert list(map(str, downloads.iterdir())) == [r["path"]] and r["sentences"] == voice["count"]
    assert client.post("/api/sessions/999/voice").status_code == 400
    with client.websocket_connect("ws://127.0.0.1/ws/events", headers=UI) as ws:  # 設定画面から戻っても、ボタンが残る
        assert wait_for(ws, lambda e: e["type"] == "voice") == voice


def test_export_from_the_command_line(saved, capsys, downloads):
    config, store, make = saved
    make((0, 100, 100, 1))
    data = f"app.data_dir={config['app']['data_dir']}"
    assert main_module.main(["--set", data, "voice"]) == 0
    assert str(next(downloads.iterdir())) in capsys.readouterr().out
    assert main_module.main(["--set", data, "voice", "--session", "99"]) == 1


def test_sound_is_handed_over_after_the_start_is_told(world, tmp_path, monkeypatch):  # noqa: F811
    """元の音を下げる合図より先に、保存の仕事を挟まない。"""
    world.config["app"]["data_dir"] = str(tmp_path)
    world.config["voice"]["save"] = True
    order = []
    add = VoiceRecorder.add
    monkeypatch.setattr(VoiceRecorder, "add", lambda self, i, wav: (order.append("save"), add(self, i, wav)))
    world.on_event = lambda e: e["type"] == "speaking" and order.append(e["event"])
    world.run(speech((2, 1)))
    assert order == ["start", "save", "end"]
    assert isinstance(world.tts.synthesize("a", 1, 1.0), TtsResult)
