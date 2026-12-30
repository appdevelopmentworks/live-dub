import json
import os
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
from livedub.sources.live import HEADER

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
        c.app_manager = manager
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
        assert ws.receive_json() == {"type": "paused", "paused": False}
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


def test_toggle_pauses_and_resumes_and_a_new_screen_is_told(client):
    """ショートカットは、いまどちらかを知らずに押される。画面は、開き直しても合っていないといけない。"""
    client.post("/api/session/start", json={"file": str(client.file), "mute": True})
    with client.websocket_connect("ws://127.0.0.1/ws/events", headers=UI) as ws:
        if client.app_manager.state != "running":
            wait_for(ws, lambda e: e.get("state") == "running")
        for paused in (True, False, True):
            assert client.post("/api/speak/toggle").status_code == 200
            assert wait_for(ws, lambda e: e == {"type": "paused", "paused": paused})
        with client.websocket_connect("ws://127.0.0.1/ws/events", headers=UI) as again:
            assert again.receive_json()["state"] == "running"
            assert again.receive_json() == {"type": "paused", "paused": True}


def test_actions_without_a_session(client):
    for path in ("session/stop", "speak/pause", "speak/resume", "speak/toggle", "speak/skip"):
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


def send_sound(ws, start_us, seconds, value):
    for i in range(round(seconds / 0.02)):
        t = start_us + i * 20000
        ws.send_bytes(np.array([(t, 1.0)], HEADER).tobytes() + np.full(320, value, "<f4").tobytes())


def test_live_session(client):
    with client.websocket_connect("ws://127.0.0.1/ws/events", headers=UI) as ui:
        assert client.post("/api/session/start", json={"source": "process_include", "name": "chrome.exe", "mute": True}).status_code == 200
        with client.websocket_connect("ws://127.0.0.1/ws/audio") as rust:
            # 読み上げの音を出すのはこのプロセスなので、除いてもらう番号もこれでないといけない
            assert rust.receive_json() == {"frame_ms": 20, "stall_after_sec": 5, "engine_pid": os.getpid()}
            rust.send_json({"type": "clock"})
            clock_us = rust.receive_json()["clock_us"]
            assert abs(clock_us - time.perf_counter_ns() // 1000) < 1_000_000
            wait_for(ui, lambda e: e.get("state") == "running")
            time.sleep(0.05)
            now = time.perf_counter_ns() // 1000
            send_sound(rust, now, 1, 0.1)
            send_sound(rust, now + 1_000_000, 1, 0.0)
            assert wait_for(ui, lambda e: e["type"] == "source")["text"] == "This is a full test sentence."
            rust.send_text(json.dumps({"type": "end", "message": "取り込み元のアプリが終わりました"}))
            seen = []
            wait_for(ui, lambda e: seen.append(e) or (e.get("state") == "stopped" and "id" not in e))
            assert [e["message"] for e in seen if e["type"] == "error"] == ["取り込み元のアプリが終わりました"]
            # アプリが終わっても、残りの文は最後まで読む
            assert [e["event"] for e in seen if e["type"] == "speaking"] == ["start", "end"]


def test_stopping_closes_the_audio_connection(client):
    client.post("/api/session/start", json={"source": "process_exclude", "name": "全部", "mute": True})
    with client.websocket_connect("ws://127.0.0.1/ws/audio") as rust:
        rust.receive_json()
        client.post("/api/session/stop")
        for _ in range(200):
            time.sleep(0.01)
            send_sound(rust, 0, 0.02, 0.0)
        with pytest.raises(WebSocketDisconnect):
            rust.receive_json()


def test_audio_is_refused_without_a_live_session_or_from_a_browser(client):
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("ws://127.0.0.1/ws/audio") as ws:
        ws.receive_json()
    client.post("/api/session/start", json={"source": "process_include", "name": "x", "mute": True})
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("ws://127.0.0.1/ws/audio", headers=UI) as ws:
        ws.receive_json()


def test_control_tells_rust_when_the_voice_plays(client):
    client.post("/api/session/start", json={"source": "process_include", "name": "x", "mute": True})
    with client.websocket_connect("ws://127.0.0.1/ws/control") as control:
        hello = control.receive_json()
        assert hello["engine_pid"] == os.getpid() and 0 < hello["level"] < 1 and hello["compensate"] is True
        with client.websocket_connect("ws://127.0.0.1/ws/events", headers=UI) as ui:
            with client.websocket_connect("ws://127.0.0.1/ws/audio") as rust:
                rust.receive_json()
                wait_for(ui, lambda e: e.get("state") == "running")
                time.sleep(0.05)
                now = time.perf_counter_ns() // 1000
                send_sound(rust, now, 1, 0.1)
                send_sound(rust, now + 1_000_000, 1, 0.0)
                start = control.receive_json()
                assert start["type"] == "tts_start"
                client.post("/api/session/stop")
                assert control.receive_json() == {"type": "tts_end", "utt": start["utt"]}
        with pytest.raises(WebSocketDisconnect):  # セッションが終わると切れる
            control.receive_json()


def test_control_is_refused_without_a_live_session_or_from_a_browser(client):
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("ws://127.0.0.1/ws/control") as ws:
        ws.receive_json()
    client.post("/api/session/start", json={"source": "process_include", "name": "x", "mute": True})
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("ws://127.0.0.1/ws/control", headers=UI) as ws:
        ws.receive_json()
