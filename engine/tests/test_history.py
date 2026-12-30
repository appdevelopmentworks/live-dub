"""履歴、字幕の書き出し、消去。"""

import pytest

from livedub import history
from livedub.exports import ExportError
from livedub.recording import session_dir
from livedub.store import SegmentRow, Store, Utterance
from livedub.subtitles import cues, to_markdown, to_srt
from test_api import UI, client, wait_for  # noqa: F401


def row(start, end, en, ja="", mode="full"):
    return {"src_start_ms": start, "src_end_ms": end, "src_text": en, "ja_text": ja, "mode": mode}


ROWS = [row(1000, 3500, "Hello there.", "こんにちは。"), row(3500, 3900, "Okay.", mode="filler"),
        row(3_725_004, 3_725_104, "Bye.", "さようなら。")]


def test_srt():
    assert to_srt(ROWS, "srt-ja", 2.0) == ("1\n00:00:01,000 --> 00:00:03,500\nこんにちは。\n\n"
                                           "2\n01:02:05,004 --> 01:02:07,004\nさようなら。\n")
    both = to_srt(ROWS, "srt-both", 2.0)
    assert "こんにちは。\nHello there.\n" in both and "\nOkay.\n" in both  # 訳がない文は英語だけ
    assert to_srt([], "srt-ja", 2.0) == ""


def test_short_cues_are_extended_but_never_overlap():
    rows = [row(0, 300, "a"), row(1000, 1200, "b"), row(1200, 9000, "c"), row(8000, 9500, "d")]
    got = [(a, b) for a, b, _ in cues(rows, "srt-en", 2.0)]
    assert got == [(0, 1000), (1000, 1200), (1200, 8000), (8000, 10000)]


def test_markdown_keeps_symbols_as_text():
    md = to_markdown({"started_at": "2026-12-29T23:00:19+09:00", "source_name": "a_b.exe"}, [*ROWS, row(0, 1, "use *args", "*args を使います。")])
    assert md.startswith("# LiveDub 字幕 2026-12-29 23:00\n\n取り込み元：a\\_b.exe\n\n**00:00** \\*args を使います。  \nuse \\*args\n")
    assert "**1:02:05** さようなら。  \nBye." in md


@pytest.fixture
def filled(config, tmp_path):
    config["app"]["data_dir"] = str(tmp_path)
    store = Store(tmp_path / "livedub.sqlite")
    ids = []
    for n in range(2):
        sid = store.start_session("file", f"{n}.wav", config.data)
        seg = SegmentRow(sid, 0, 0, 0, 0, "end")
        store.save(seg)
        for r in ROWS:
            u = Utterance(sid, [seg.id], r["src_text"], r["src_start_ms"], r["src_end_ms"], ja_text=r["ja_text"], mode=r["mode"],
                          play_start_ms=r["src_end_ms"] + 2000 + n * 1000 if r["ja_text"] else None)
            store.save(u)
        folder = session_dir(config, sid) / "tts"
        folder.mkdir(parents=True)
        (folder / f"{u.id:06d}.wav").write_bytes(b"x")
        ids.append(sid)
    store.end_session(ids[0])
    yield config, store, ids
    store.close()


def test_list_is_newest_first(filled):
    config, store, ids = filled
    got = history.sessions(config, store)
    assert [(s["id"], s["sentences"], s["voices"], s["lag_sec"]) for s in got] == [(ids[1], 2, 1, 3.0), (ids[0], 2, 1, 2.0)]
    assert got[0]["sec"] == pytest.approx(3725.104)  # 終わりの時刻がないので、最後の文まで
    assert 0 <= got[1]["sec"] < 5


def test_a_session_without_sentences_is_listed(config, tmp_path):
    config["app"]["data_dir"] = str(tmp_path)
    store = Store(tmp_path / "livedub.sqlite")
    sid = store.start_session("file", "x", config.data)
    s, = history.sessions(config, store)
    assert (s["sentences"], s["lag_sec"], s["sec"], s["voices"]) == (0, None, 0, 0)
    with pytest.raises(ExportError, match="字幕がありません"):
        history.export_subtitles(config, store, sid, "md")
    store.close()


def test_export_writes_to_the_chosen_folder(filled, downloads, tmp_path):
    config, store, ids = filled
    path = history.export_subtitles(config, store, ids[0], "srt-ja")
    assert path.parent == downloads and path.name.endswith(f"_{ids[0]}.ja.srt")
    assert path.read_bytes().decode() == to_srt(ROWS, "srt-ja", 2.0)
    config["export"]["dir"] = str(tmp_path)
    assert history.export_subtitles(config, store, ids[0], "md").parent == tmp_path
    for bad in ((ids[0], "exe"), (999, "md"), (0, "md")):
        with pytest.raises(ExportError):
            history.export_subtitles(config, store, *bad)


def test_delete_removes_only_that_session_and_only_our_files(filled):
    config, store, (a, b) = filled
    kept = session_dir(config, a) / "voice.wav"  # 前の版で書き出した1本の WAV
    kept.write_bytes(b"x")
    history.delete(config, store, a)
    assert [s["id"] for s in store.sessions()] == [b] and kept.exists() and not (session_dir(config, a) / "tts").exists()
    assert not store.segments(a) and len(store.utterances(b)) == 3
    history.delete(config, store, b)
    assert not session_dir(config, b).exists()
    with pytest.raises(ExportError):
        history.delete(config, store, b)


def test_nothing_is_forgotten_when_a_file_cannot_be_deleted(filled, monkeypatch):
    config, store, (a, _) = filled
    monkeypatch.setattr("pathlib.Path.unlink", lambda self, *x, **k: (_ for _ in ()).throw(PermissionError("使用中")))
    with pytest.raises(ExportError, match="使用中"):
        history.delete(config, store, a)
    assert store.session(a)


def test_history_from_the_screen(client, downloads):  # noqa: F811
    with client.websocket_connect("ws://127.0.0.1/ws/events", headers=UI) as ws:
        client.post("/api/session/start", json={"file": str(client.file), "mute": True})
        sid = wait_for(ws, lambda e: e.get("state") == "running")["id"]
        wait_for(ws, lambda e: e["type"] == "translation")
        assert client.delete(f"/api/sessions/{sid}").status_code == 409  # 動いているものは消せない
        client.post("/api/session/stop")
        wait_for(ws, lambda e: e.get("state") == "stopped" and "id" not in e)
    assert [s["id"] for s in client.get("/api/sessions").json()] == [sid]
    assert client.get(f"/api/sessions/{sid}").json()[0]["ja"] == "これはテストです。"
    r = client.post(f"/api/sessions/{sid}/export?format=srt-both")
    assert [str(p) for p in downloads.iterdir()] == [r.json()["path"]]
    assert client.post(f"/api/sessions/{sid}/export?format=zip").status_code == 400
    assert client.delete(f"/api/sessions/{sid}", headers=UI).status_code == 200
    assert client.get("/api/sessions").json() == [] and client.get(f"/api/sessions/{sid}").status_code == 404


def test_reading_from_many_threads_at_once(filled):
    """画面は同時にいくつも問い合わせる。結果を読み終わる前に、別の問い合わせに割り込まれてはいけない。"""
    from concurrent.futures import ThreadPoolExecutor

    _, store, (a, b) = filled
    want = {i: (store.session(i), store.utterances(i)) for i in (a, b)}
    with ThreadPoolExecutor(16) as pool:
        assert all(pool.map(lambda i: (store.session(i), store.utterances(i)) == want[i], [a, b] * 1000))
