import subprocess
import sys

import httpx
import pytest
from fastapi.testclient import TestClient

from livedub import main as main_module
from livedub.api import routes
from livedub.check import CheckItem


def test_port_is_first_stdout_line_and_logs_go_to_stderr(tmp_path):
    p = subprocess.Popen([sys.executable, "-m", "livedub.main", "--set", f"app.data_dir={tmp_path}", "--port", "0"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        line = p.stdout.readline().strip()
        assert line.startswith("PORT=")
        url = f"http://127.0.0.1:{int(line[5:])}/api/health"
        assert httpx.get(url, trust_env=False, timeout=10).json()["ok"] is True
    finally:
        p.kill()
        out, err = p.communicate()
    assert out == "" and "/api/health" in err


def test_api(config, monkeypatch):
    monkeypatch.setattr(routes, "run_checks", lambda c: [CheckItem("g", "n", "fail", "d", "f")])
    client = TestClient(routes.create_app(config), base_url="http://127.0.0.1")
    assert client.get("/api/check").json() == {
        "ok": False, "items": [{"group": "g", "name": "n", "status": "fail", "detail": "d", "fix": "f"}]}
    assert client.get("/api/health", headers={"host": "example.com"}).status_code == 400
    r = client.get("/api/health", headers={"origin": "http://localhost:3410"})
    assert r.headers["access-control-allow-origin"] == "http://localhost:3410"


@pytest.mark.parametrize("status,code", [("ok", 0), ("warn", 0), ("fail", 1)])
def test_check_exit_code(monkeypatch, tmp_path, status, code):
    monkeypatch.setattr("livedub.check.run_checks", lambda c: [CheckItem("g", "n", status, "d")])
    assert main_module.main(["--set", f"app.data_dir={tmp_path}", "check"]) == code


def test_bad_config_is_reported(tmp_path, capsys):
    assert main_module.main(["--config", str(tmp_path / "none.toml"), "check"]) == 1
    assert "設定ファイルがありません" in capsys.readouterr().err


def test_bench_arguments():
    a = main_module.build_parser().parse_args(["bench", "asr", "--file", "x.wav", "--chunks", "3,5"])
    assert a.chunks == [3, 5] and a.kind == "asr"
    with pytest.raises(SystemExit):
        main_module.build_parser().parse_args(["bench", "asr", "--file", "x.wav", "--chunks", "0"])


def test_server_accepts_websocket(tmp_path):
    """TestClient は WebSocket を自前で処理するので、本物のサーバーでもつながることを確かめる。"""
    import os
    import subprocess
    import sys

    from websockets.sync.client import connect

    p = subprocess.Popen([sys.executable, "-m", "livedub.main", "--set", f"app.data_dir={tmp_path}", "--port", "0"], stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, env={**os.environ, "PYTHONUTF8": "1"})
    try:
        port = int(p.stdout.readline().removeprefix("PORT="))
        with connect(f"ws://127.0.0.1:{port}/ws/events", origin="http://localhost:3410", open_timeout=10) as ws:
            assert '"stopped"' in ws.recv(timeout=5)
    finally:
        p.kill()
        p.wait()
