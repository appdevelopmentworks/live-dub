import time

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from livedub.api import sessions
from livedub.api.hub import Hub
from livedub.api.routes import create_app
from livedub.api.sessions import SessionManager
from livedub.engines import Engines
from livedub.engines.fake import FakeAsr, FakeLlm, FakeTts

UI = {"origin": "http://localhost:3410"}


@pytest.fixture
def client(config, tmp_path, monkeypatch):
    config.data["app"]["data_dir"] = str(tmp_path)
    voice = np.concatenate([np.full(16000, 0.1), np.zeros(16000)]).astype(np.float32)
    monkeypatch.setattr(sessions, "read_audio", lambda p: np.tile(voice, 30))
    hub = Hub()
    manager = SessionManager(config, hub.emit, lambda c: Engines(FakeAsr(texts=["This is a full test sentence."]), FakeLlm(), FakeTts()),
                             lambda: lambda f: float(np.abs(f).max() > 0.01))
    with TestClient(create_app(config, manager, hub), base_url="http://127.0.0.1") as c:
        c.file = tmp_path / "音.wav"
        c.file.write_bytes(b"x")
        yield c


def wait_for(ws, match):
    for _ in range(200):
        e = ws.receive_json()
        if match(e):
            return e
    raise AssertionError("来ない")


def test_session_from_start_to_stop(client):
    with client.websocket_connect("ws://127.0.0.1/ws/events", headers=UI) as ws:
        assert ws.receive_json() == {"type": "session", "state": "stopped"}
        assert client.post("/api/session/start", json={"file": f'"{client.file}"', "mute": True}).status_code == 200
        wait_for(ws, lambda e: e.get("state") == "running")
        assert client.post("/api/session/start", json={"file": str(client.file)}).status_code == 409
        assert wait_for(ws, lambda e: e["type"] == "source")["text"] == "This is a full test sentence."
        assert wait_for(ws, lambda e: e["type"] == "translation")["text"] == "これはテストです。"
        assert "sections" in wait_for(ws, lambda e: e["type"] == "lag")
        for action in ("pause", "resume", "skip"):
            assert client.post(f"/api/speak/{action}", headers=UI).status_code == 200
        assert client.post("/api/session/stop", headers=UI).status_code == 200
        wait_for(ws, lambda e: e.get("state") == "stopped" and "id" not in e)
    # 止めたあと、もう一度始められる
    assert client.post("/api/session/start", json={"file": str(client.file), "mute": True}).status_code == 200


def test_actions_without_a_session(client):
    for path in ("session/stop", "speak/pause", "speak/resume", "speak/skip"):
        assert client.post(f"/api/{path}").status_code == 409
    r = client.post("/api/session/start", json={"file": "C:/none.wav"})
    assert r.status_code == 400 and "ありません" in r.json()["detail"]


def test_other_sites_are_rejected(client):
    bad = {"origin": "https://example.com"}
    assert client.post("/api/session/stop", headers=bad).status_code == 403
    assert client.get("/api/health", headers=bad).status_code == 403
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("ws://127.0.0.1/ws/events", headers=bad) as ws:
        ws.receive_json()


def test_engine_failure_is_reported_and_state_returns(client, monkeypatch):
    def broken(path):
        raise sessions.EngineError("音声を読めないファイルです")
    monkeypatch.setattr(sessions, "read_audio", broken)
    with client.websocket_connect("ws://127.0.0.1/ws/events") as ws:
        client.post("/api/session/start", json={"file": str(client.file), "mute": True})
        assert "読めない" in wait_for(ws, lambda e: e["type"] == "error")["message"]
        wait_for(ws, lambda e: e.get("state") == "stopped")
    time.sleep(0.05)
    assert client.post("/api/session/stop").status_code == 409
