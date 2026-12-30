"""測定画面：遅れの集計、時刻の書き出し、訳の評価（M5）、読む速さの評価（M6）。"""

import csv
import io

import pytest

from livedub import measure
from livedub.engines.base import EngineError
from livedub.engines.fake import FakeLlm
from livedub.exports import ExportError
from livedub.main import main
from livedub.store import SegmentRow, Store, Utterance
from test_api import UI, client, wait_for  # noqa: F401


def add(store, sid, n, mode="full", **kw):
    """n 番目の文。話し終わりから 2 秒後に読み始め、6 字を 1.25 倍で 0.8 秒かけて読む。"""
    start = n * 5000
    seg = SegmentRow(sid, start, start + 3000, start + 3000, start + 3100, "end", start + 3100, start + 3300)
    store.save(seg)
    spoken = mode in ("full", "summary")
    u = Utterance(sid, [seg.id], f"Sentence {n}.", start, start + 3000, start + 3400, start + 3400, start + 3500, start + 4000,
                  "" if mode in ("filler", "untranslated") else f"訳の{n:03d}。", mode, level=n % 2,
                  **({"tts_start_ms": start + 4000, "tts_end_ms": start + 4500, "audio_sec": 0.8, "speed": 1.25,
                      "play_start_ms": start + 5000, "play_end_ms": start + 5800} if spoken else {}))
    for k, v in kw.items():
        setattr(u, k, v)
    store.save(u)
    return u.id


@pytest.fixture
def filled(config, tmp_path):
    config["app"]["data_dir"] = str(tmp_path)
    config["measure"]["rating_sentences"] = 4
    store = Store(tmp_path / "livedub.sqlite")
    sid = store.start_session("file", "a.wav", config.data)
    modes = ["full"] * 5 + ["filler", "summary", "skipped", "untranslated", "summary"]
    ids = [add(store, sid, n, m) for n, m in enumerate(modes)]
    yield config, store, sid, ids
    store.close()


def test_view_has_the_numbers_and_one_point_per_spoken_sentence(filled):
    config, store, sid, ids = filled
    v = measure.view(config, store, sid)
    assert v["lag"]["median"] == 2 and v["count"] == 9 and v["modes"]["skipped"] == 1  # 相づちは数えない
    assert [p["id"] for p in v["points"]] == [*ids[:5], ids[6], ids[9]]
    assert v["points"][1] | {"en": "", "ja": ""} == {"id": ids[1], "at_sec": 8, "lag_sec": 2, "en": "", "ja": ""}
    assert v["chars_per_sec"] == pytest.approx(6) and v["goals"]["goal_median_sec"] == 3
    with pytest.raises(ExportError):
        measure.view(config, store, 99)


def test_view_of_a_session_where_nothing_was_spoken(config, tmp_path):
    store = Store(tmp_path / "x.sqlite")
    sid = store.start_session("file", "a", config.data)
    v = measure.view(config, store, sid)
    assert v["lag"] is None and v["points"] == [] and v["chars_per_sec"] is None
    with pytest.raises(ExportError, match="文がありません"):
        measure.export_times(config, store, sid)
    store.close()


def test_times_are_exported_for_every_sentence(filled, downloads):
    config, store, sid, ids = filled
    path = measure.export_times(config, store, sid)
    assert path.parent == downloads and path.name.endswith(f"_{sid}.times.csv")
    rows = list(csv.DictReader(io.StringIO(path.read_bytes().decode("utf-8-sig"), newline="")))
    assert [int(r["id"]) for r in rows] == ids
    assert rows[0]["cut_ms"] == "3100" and rows[0]["play_end_ms"] == "5800" and rows[0]["lag_sec"] == "2.0"
    assert rows[7]["play_start_ms"] == "" and rows[7]["lag_sec"] == ""


def test_the_same_sentences_are_picked_every_time(filled):
    config, store, sid, ids = filled
    first = measure.rating(config, store, sid)["items"]
    assert first == measure.rating(config, store, sid)["items"] and len(first) == 4
    picked = [i["utterance_id"] for i in first]
    assert picked == sorted(picked) and set(picked) <= {*ids[:5], ids[6], ids[9]}  # 訳した文だけ、出てきた順
    config["measure"]["rating_sentences"] = 30
    assert len(measure.rating(config, store, sid)["items"]) == 7


def test_scores_are_kept_and_averaged_by_kind(filled):
    config, store, sid, ids = filled
    config["measure"]["rating_sentences"] = 30
    assert measure.rating(config, store, sid)["results"] == []
    for uid, score in ((ids[0], 5), (ids[1], 2), (ids[1], 4), (ids[6], 3)):  # 付け直せる
        measure.rate(config, store, sid, uid, [0], score)
    r = measure.rating(config, store, sid)
    assert {i["utterance_id"]: i["score"] for i in r["items"] if i["score"]} == {ids[0]: 5, ids[1]: 4, ids[6]: 3}
    assert [(x["own"], x["mode"], x["count"], x["mean"], x["scores"]) for x in r["results"]] == [
        (True, "full", 2, 4.5, [0, 0, 0, 1, 1]), (True, "summary", 1, 3, [0, 0, 1, 0, 0])]
    for bad in ((ids[0], [0], 6), (ids[0], [0], 0), (ids[0], [9], 3), (ids[5], [0], 3), (ids[0], [], 3)):
        with pytest.raises(ExportError):
            measure.rate(config, store, sid, *bad)


def test_retranslating_uses_the_recorded_context(filled):
    config, store, sid, ids = filled
    config["measure"]["rating_sentences"] = 30
    llm = FakeLlm()
    assert measure.retranslate(config, store, sid, llm, "low", ["full", "summary"]) == (14, [])
    last_full = llm.messages[12][1]["content"]  # 最後の文（9）の通常の訳。前の3文は 4、6、7（飛ばした文も訳はある）
    assert "Sentence 9." in last_full and "訳の004。" in last_full and "訳の007。" in last_full and "訳の003。" not in last_full
    assert "要点だけ" not in llm.messages[12][0]["content"] and "要点だけ" in llm.messages[13][0]["content"]


def test_each_translation_is_rated_without_showing_its_kind(filled):
    config, store, sid, ids = filled
    measure.retranslate(config, store, sid, FakeLlm(text="新しい訳。", summary="短い訳。"), "low", ["full", "summary"])
    items = measure.rating(config, store, sid)["items"]
    assert len(items) == 12 and all(set(i) == {"utterance_id", "en", "ja", "translations", "score"} for i in items)
    orders = {tuple(i["ja"][:3] for i in items if i["utterance_id"] == u) for u in {i["utterance_id"] for i in items}}
    assert len(orders) > 1  # 並びから種類が分からない
    for i in items:
        measure.rate(config, store, sid, i["utterance_id"], i["translations"], 5 if i["ja"] == "新しい訳。" else 2)
    results = {(x["own"], x["think"], x["mode"]): x["mean"] for x in measure.rating(config, store, sid)["results"]}
    assert results[(False, "low", "full")] == 5 and results[(False, "low", "summary")] == 2


def test_the_same_words_are_rated_once(filled):
    config, store, sid, ids = filled
    config["measure"]["rating_sentences"] = 30
    measure.rate(config, store, sid, ids[0], [0], 4)
    measure.retranslate(config, store, sid, FakeLlm(text="訳の000。", summary="訳の000。"), "low", ["full", "summary"])
    r = measure.rating(config, store, sid)
    item, = [i for i in r["items"] if i["utterance_id"] == ids[0]]
    assert len(item["translations"]) == 3 and item["score"] == 4  # 前に付けた点が、同じ訳にも効く
    assert [x["count"] for x in r["results"]] == [1, 1, 1]


def test_retranslating_again_drops_only_the_scores_of_changed_words(filled):
    config, store, sid, ids = filled

    def again(text):
        measure.retranslate(config, store, sid, FakeLlm(text=text), "low", ["full"])
        return [i for i in measure.rating(config, store, sid)["items"] if i["translations"] != [0]]
    first = again("新しい訳。")
    measure.rate(config, store, sid, first[0]["utterance_id"], first[0]["translations"], 5)
    assert [i["score"] for i in again("新しい訳。")] == [5, None, None, None]
    assert [i["score"] for i in again("別の訳。")] == [None] * 4


def test_a_failed_translation_is_reported_and_the_rest_continue(filled):
    config, store, sid, ids = filled
    assert measure.retranslate(config, store, sid, FakeLlm(text=""), "low", ["full"]) == (0, ["訳が空でした"] * 4)
    llm = FakeLlm()
    llm.error = EngineError("落ちた")
    assert measure.retranslate(config, store, sid, llm, "low", ["full"]) == (0, ["落ちた"] * 4)


def test_deleting_a_session_deletes_its_scores(filled):
    config, store, sid, ids = filled
    measure.retranslate(config, store, sid, FakeLlm(), "low", ["full"])
    for i in measure.rating(config, store, sid)["items"]:
        measure.rate(config, store, sid, i["utterance_id"], i["translations"], 1)
    store.delete_session(sid)
    again = store.start_session("file", "b.wav", config.data)  # SQLite は、消した番号をまた使う
    for n in range(5):
        add(store, again, n)
    r = measure.rating(config, store, again)
    assert r["results"] == [] and all(i["translations"] == [0] for i in r["items"])


def test_listening_starts_with_the_fastest(config, tmp_path):
    config["measure"].update({"listen_sentences": 3, "listen_speeds": [1.0, 1.5]})
    store = Store(tmp_path / "x.sqlite")
    voice = ("声", "ノーマル")
    v = measure.listening(config, store, voice)
    assert [i["speed"] for i in v["items"]] == [1.5] * 3 + [1.0] * 3 and v["results"] == []
    assert {i["index"] for i in v["items"][:3]} == {0, 1, 2} and v["voice"] == "声（ノーマル）"
    measure.heard(config, store, voice, 0, 1.5, "no")
    measure.heard(config, store, voice, 0, 1.5, "partly")
    measure.heard(config, store, voice, 1, 1.5, "ok")
    v = measure.listening(config, store, voice)
    assert v["results"] == [{"speed": 1.5, "ok": 1, "partly": 1, "no": 0}]
    assert {i["index"]: i["result"] for i in v["items"][:3]} == {0: "partly", 1: "ok", 2: None}
    assert measure.listening(config, store, ("別の声", "ノーマル"))["results"] == []
    for bad in ((3, 1.5, "ok"), (-1, 1.5, "ok"), (0, 1.3, "ok"), (0, 1.5, "yes")):
        with pytest.raises(ExportError):
            measure.heard(config, store, voice, *bad)
    measure.forget_heard(store, voice)
    assert measure.listening(config, store, voice)["results"] == []
    store.close()


def test_measuring_from_the_screen(client, downloads):  # noqa: F811
    with client.websocket_connect("ws://127.0.0.1/ws/events", headers=UI) as ws:
        client.post("/api/session/start", json={"file": str(client.file), "mute": True})
        sid = wait_for(ws, lambda e: e.get("state") == "running")["id"]
        wait_for(ws, lambda e: e["type"] == "lag")
        assert client.get(f"/api/sessions/{sid}/ratings").status_code == 409  # 文が増えると、選ぶ文が変わる
        client.post("/api/session/stop")
        wait_for(ws, lambda e: e.get("state") == "stopped" and "id" not in e)
    assert client.get(f"/api/sessions/{sid}/measure").json()["points"][0]["ja"] == "これはテストです。"
    assert client.get("/api/sessions/999/measure").status_code == 404
    path = client.post(f"/api/sessions/{sid}/times").json()["path"]
    assert [str(p) for p in downloads.iterdir()] == [path]
    item = client.get(f"/api/sessions/{sid}/ratings").json()["items"][0]
    body = {"utterance_id": item["utterance_id"], "translations": item["translations"], "score": 4}
    assert client.put(f"/api/sessions/{sid}/ratings", json=body).json()["results"][0]["mean"] == 4
    assert client.put(f"/api/sessions/{sid}/ratings", json=body | {"score": 9}).status_code == 400


def test_listening_from_the_screen(client, monkeypatch):  # noqa: F811
    from livedub.api import routes, sessions
    from livedub.engines.fake import FakeTts
    played = []

    class Player:
        def __init__(self, clock, device):
            pass

        def play(self, sound, on_start):
            played.append(round(sound.audio_sec, 2))

        def close(self):
            pass
    monkeypatch.setattr(routes, "list_styles", lambda c: FakeTts().styles())
    monkeypatch.setattr(sessions, "SoundPlayer", Player)
    first = client.get("/api/listening").json()["items"][0]
    where = {"index": first["index"], "speed": first["speed"]}
    assert client.post("/api/listening/play", json=where).status_code == 200
    assert played == [round(len(first["text"]) / 6 / first["speed"], 2)]
    assert client.post("/api/listening/play", json={"index": 0, "speed": 9}).status_code == 400
    assert client.put("/api/listening", json=where | {"result": "ok"}).json()["results"] == [
        {"speed": first["speed"], "ok": 1, "partly": 0, "no": 0}]
    assert client.delete("/api/listening").json()["results"] == []


def test_retranslate_command(filled, monkeypatch, capsys):
    from contextlib import nullcontext

    from livedub import bench
    config, store, sid, ids = filled
    monkeypatch.setattr(bench, "restore_llm", lambda c: nullcontext(True))
    monkeypatch.setattr(bench, "load_llm", lambda c, think: (FakeLlm(), think))
    run = ["--set", f"app.data_dir={config['app']['data_dir']}", "--set", "measure.rating_sentences=4", "retranslate", "--session", str(sid)]
    assert main([*run, "--think", "low,false", "--mode", "summary"]) == 0
    assert capsys.readouterr().out.count("：4 件を訳し直しました") == 2
    assert {(t["think"], t["mode"]) for t in store.translations(sid)} == {("low", "summary"), ("false", "summary")}
    assert main([*run[:-1], "999"]) == 1
