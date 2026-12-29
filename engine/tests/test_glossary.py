import pytest

from livedub.glossary import GlossaryError, parse_csv, term, to_csv
from livedub.store import Store, open_store
from test_api import UI, client, wait_for  # noqa: F401


def test_terms_fit_on_one_line():
    assert term(" fine\n tuning ", "ファイン\tチューニング") == {"en": "fine tuning", "ja": "ファイン チューニング", "note": ""}
    for bad in (("", "訳"), ("en", "  "), (None, None)):
        with pytest.raises(GlossaryError):
            term(*bad)


def test_csv_round_trip_and_excel():
    terms = [term("a,b", 'カンマと"引用符"', "メモ"), term("GPU", "GPU")]
    assert parse_csv(to_csv(terms)) == (terms, 0)
    assert parse_csv("英語,訳,メモ\r\nGPU,ジーピーユー\r\n,訳だけ\r\n\r\n".encode("cp932")) == ([term("GPU", "ジーピーユー")], 1)
    assert parse_csv("token,トークン".encode()) == ([term("token", "トークン")], 0)  # 見出しがなくてもよい
    assert parse_csv(b"") == ([], 0)
    for bad in (b"\x81", 'a,"b'.encode()):
        with pytest.raises(GlossaryError):
            parse_csv(bad)


def test_examples_are_copied_only_once(config, tmp_path):
    config["app"]["data_dir"] = str(tmp_path)
    store = open_store(config)
    assert [t["en"] for t in store.glossary()] == ["attention", "fine-tuning", "token"]
    for t in store.glossary():
        store.delete_term(t["en"])
    store.close()
    store = open_store(config)
    assert store.glossary() == [] == config.data["glossary"]  # 全部消したら、消えたまま
    store.close()


def test_same_word_in_another_case_is_one_term(tmp_path):
    store = Store(tmp_path / "t.sqlite")
    assert store.put_terms([term("gpu", "a"), term("GPU", "b", "m")]) == 1
    assert store.glossary() == [{"en": "GPU", "ja": "b", "note": "m"}]
    assert store.put_terms([term("GPUs", "c")], instead_of="gpu") == 1
    assert [t["en"] for t in store.glossary()] == ["GPUs"]
    store.close()


def test_glossary_from_the_screen(client, downloads):  # noqa: F811
    assert len(client.get("/api/glossary").json()) == 3
    r = client.put("/api/glossary", json={"en": "Claude", "ja": "クロード", "note": "AI の名前"}, headers=UI).json()
    assert {"en": "Claude", "ja": "クロード", "note": "AI の名前"} in r
    r = client.put("/api/glossary", json={"en": "claude", "ja": "Claude"}).json()  # メモを送らなければ、残る
    assert {"en": "claude", "ja": "Claude", "note": "AI の名前"} in r and len(r) == 4
    r = client.put("/api/glossary", json={"en": "Claude Code", "ja": "Claude Code", "instead_of": "claude"}).json()
    assert {"en": "Claude Code", "ja": "Claude Code", "note": "AI の名前"} in r and len(r) == 4
    assert client.put("/api/glossary", json={"en": " ", "ja": "x"}).status_code == 400
    path = client.post("/api/glossary/export").json()["path"]
    assert [str(p) for p in downloads.iterdir()] == [path]
    assert len(client.request("DELETE", "/api/glossary", params={"en": "token"}).json()) == 3
    data = next(downloads.iterdir()).read_bytes()
    assert client.post("/api/glossary/import", content=data).json() == {"added": 1, "changed": 3, "skipped": 0}
    assert client.post("/api/glossary/import", content=b"\x81").status_code == 400


def test_the_next_session_uses_the_edited_glossary(client):  # noqa: F811
    def run():
        with client.websocket_connect("ws://127.0.0.1/ws/events", headers=UI) as ws:
            client.post("/api/session/start", json={"file": str(client.file), "mute": True})
            wait_for(ws, lambda e: e["type"] == "translation")
            client.put("/api/glossary", json={"en": "sentence", "ja": "センテンス"})  # 途中の変更は、次から
            wait_for(ws, lambda e: e["type"] == "translation")
            client.post("/api/session/stop")
            wait_for(ws, lambda e: e.get("state") == "stopped" and "id" not in e)
        return client.app_manager._engines

    engines = run()
    assert not any("sentence → センテンス" in m[1]["content"] for m in engines.llm.messages)
    assert engines.asr.prompts[0].startswith("attention, fine-tuning, token.")
    before = len(engines.asr.prompts)
    run()
    assert "sentence → センテンス" in engines.llm.messages[-1][1]["content"]
    assert engines.asr.prompts[before].startswith("attention, fine-tuning, sentence, token.")
