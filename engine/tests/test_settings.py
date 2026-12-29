import copy
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from livedub.api.hub import Hub
from livedub.api.routes import create_app
from livedub.api.sessions import SessionManager
from livedub.check import check_llm
from livedub.config import ConfigError, load_config
from livedub.engines import Engines
from livedub.engines.base import EngineError, EngineUnavailable
from livedub.engines.fake import FakeAsr, FakeLlm, FakeTts
from livedub.engines.llm_ollama import OllamaLlm
from livedub.settings import read_saved
from livedub.store import Store

TAGS = [
    {"name": "muse-glimmer-1.5:latest", "size": 19_234_564_765, "capabilities": ["completion", "thinking"]},
    {"name": "gemma4:latest", "size": 9_600_000_000, "capabilities": ["completion"]},
    {"name": "bge-m3:latest", "size": 1_200_000_000, "capabilities": ["embedding"]},
    {"name": "big:cloud", "size": 384, "capabilities": ["completion"], "remote_host": "https://ollama.com:443"},
    {"name": "old:latest", "size": 1_000_000_000},  # 古い Ollama は capabilities を返さない
]


def ollama(config, handler):
    return OllamaLlm(config["llm"], None, httpx.MockTransport(handler))


def tags(request):
    return httpx.Response(200, json={"models": TAGS})


def test_only_local_text_models_are_listed(config):
    assert [(m.name, m.size_gb) for m in ollama(config, tags).models()] == [
        ("muse-glimmer-1.5:latest", 19.2), ("gemma4:latest", 9.6), ("old:latest", 1.0)]


def test_a_model_that_runs_outside_this_pc_is_refused(config):
    """クラウドのモデルは、名前を設定に直接書いても使わない（英語の文が外に出るため）。"""
    config["llm"]["model"] = "big:cloud"
    sent = []

    def handler(request):
        sent.append(request.url.path)
        return tags(request)
    llm = ollama(config, handler)
    for act in (lambda: llm.warm_up(1), lambda: llm.generate([{"role": "user", "content": "secret"}])):
        with pytest.raises(EngineError, match="この PC の外"):
            act()
    assert set(sent) == {"/api/tags"}  # 文はどこにも送っていない
    assert check_llm(config, httpx.MockTransport(lambda r: httpx.Response(
        200, json={"version": "1", "models": TAGS})))[-1].status == "fail"


def test_drop_unloads_only_loaded_models(config):
    seen = []

    def handler(request):
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "a"}, {"name": "other-app"}]})
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={})
    ollama(config, handler).drop({"a", "b"}, 1)
    assert [(s["model"], s["keep_alive"]) for s in seen] == [("a", 0)]


def test_saved_settings_sit_between_the_file_and_the_command_line(tmp_path):
    path = tmp_path / "livedub.sqlite"
    assert read_saved(path) == {} and not path.exists()
    store = Store(path)
    store.save_setting("llm.model", "gemma4:latest")
    store.save_setting("services.auto_start", False)
    store.save_setting("gone.key", 1)  # 前の版にあって、いまはない項目
    store.close()
    saved = read_saved(path)
    config = load_config(saved=saved)
    assert config["llm"]["model"] == "gemma4:latest" and config["services"]["auto_start"] is False
    assert load_config(overrides=["llm.model=qwen4:latest"], saved=saved)["llm"]["model"] == "qwen4:latest"


class Made:
    """作られた翻訳エンジンを覚えておく。"""

    def __init__(self):
        self.llms = []

    def __call__(self, config):
        llm = FakeLlm(text=f"{config['llm']['model']} の訳です。")
        llm.model = config["llm"]["model"]
        self.llms.append(llm)
        return Engines(FakeAsr(), llm, FakeTts())


@pytest.fixture
def made():
    return Made()


@pytest.fixture
def client(config, tmp_path, made, monkeypatch):
    config.data["app"]["data_dir"] = str(tmp_path)
    hub = Hub()
    manager = SessionManager(config, hub.emit, made, lambda: lambda f: 0.0)
    monkeypatch.setattr("livedub.api.routes.list_models", lambda c: ollama(config, tags).models())
    with TestClient(create_app(config, manager, hub), base_url="http://127.0.0.1") as c:
        c.manager, c.config = manager, config
        yield c


def test_settings_are_saved_and_checked(client, tmp_path, downloads):
    where = {"downloads_dir": str(downloads)}
    assert client.get("/api/settings").json() == {
        "llm.model": "muse-glimmer-1.5:latest", "services.auto_start": True, "voice.save": False,
        "voice.export_dir": ""} | where
    new = {"llm.model": "gemma4:latest", "services.auto_start": False, "voice.save": True, "voice.export_dir": str(tmp_path)}
    r = client.put("/api/settings", json=new)
    assert r.json() == new | where
    assert read_saved(tmp_path / "livedub.sqlite") == new
    for bad in ({"llm.base_url": "http://example.com"}, {"services.auto_start": "yes"}, {"llm.model": 3},
                {"llm.model": "big:cloud"}, {"llm.model": "none:latest"}, {"voice.export_dir": 3},
                {"voice.export_dir": "Downloads"}, {"voice.export_dir": str(tmp_path / "none")}, {"downloads_dir": "C:/"}):
        assert client.put("/api/settings", json=bad).status_code == 400
    assert client.get("/api/settings").json() == r.json()


def test_models(client):
    r = client.get("/api/llm/models").json()
    assert r["current"] == "muse-glimmer-1.5:latest"
    assert r["models"][1] == {"name": "gemma4:latest", "size_gb": 9.6}


def test_try_translates_and_drops_the_model_used_before(client, made):
    client.put("/api/settings", json={"llm.model": "gemma4:latest"})
    r = client.post("/api/llm/try").json()
    assert r["model"] == "gemma4:latest" and len(r["results"]) == 3
    assert all(x["ja"] == "gemma4:latest の訳です。" and x["sec"] >= 0 and x["en"] for x in r["results"])
    assert made.llms[-1].dropped == {"muse-glimmer-1.5:latest"}


def test_try_reports_why_it_failed(client, made, monkeypatch):
    monkeypatch.setattr(FakeLlm, "generate", lambda self, m: (_ for _ in ()).throw(EngineError("翻訳が 5 秒たっても始まりません")))
    r = client.post("/api/llm/try").json()
    assert all(x["ja"] == "" and "5 秒" in x["error"] for x in r["results"])
    monkeypatch.setattr(FakeLlm, "warm_up", lambda self, t: (_ for _ in ()).throw(EngineUnavailable("つながりません")))
    r = client.post("/api/llm/try")
    assert r.status_code == 503 and "つながりません" in r.json()["detail"]


def wait_until(condition):
    for _ in range(500):
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("来ない")


def test_a_running_session_keeps_its_model_until_the_next_start(client, made):
    m = client.manager
    body = {"source": "process_exclude", "name": "全部", "mute": True}
    client.post("/api/session/start", json=body)
    wait_until(lambda: m.state == "running")
    client.put("/api/settings", json={"llm.model": "gemma4:latest"})
    assert m._session._config["llm"]["model"] == "muse-glimmer-1.5:latest"
    assert client.post("/api/llm/try").status_code == 409  # 使っている間は試せない
    asr = m._engines.asr
    client.post("/api/session/stop")
    wait_until(lambda: m.state == "stopped" and not m._thread.is_alive())
    client.post("/api/session/start", json=body)
    wait_until(lambda: m.state == "running")
    assert [x.model for x in made.llms] == ["muse-glimmer-1.5:latest", "gemma4:latest"]
    assert made.llms[-1].dropped == {"muse-glimmer-1.5:latest"}
    assert m._engines.asr is asr  # 文字起こしのモデルは読み込み直さない


def test_services(config, monkeypatch):
    from livedub import services

    def handler(request):
        if request.url.port == 10101:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"version": "1"})
    found = {s["app"]: s for s in services.status(config, httpx.MockTransport(handler))}
    assert found["ollama"]["running"] is True and found["aivis"]["running"] is False
    # つなぐ先を変えているなら（VOICEVOX など）、AivisSpeech は起動しない
    other = copy.deepcopy(config.data)
    other["tts"]["base_url"] = "http://127.0.0.1:50021"
    assert services.status(type(config)(other), httpx.MockTransport(handler))[1]["app"] is None


def test_unknown_setting_is_an_error():
    with pytest.raises(ConfigError):
        load_config(overrides=["llm.none=1"])
