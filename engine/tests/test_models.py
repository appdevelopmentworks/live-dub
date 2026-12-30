"""文字起こしのモデルの一覧とダウンロード。本物の Hugging Face にはつながず、この PC の中の偽物から取る。"""

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from livedub import models
from livedub.api.hub import Hub
from livedub.api.routes import create_app
from livedub.api.sessions import SessionManager
from livedub.check import CheckItem
from livedub.engines import Engines, asr_engine
from livedub.engines.base import EngineError
from livedub.engines.fake import FakeAsr, FakeLlm, FakeTts

SHA = "a" * 40
FILES = {"model.bin": bytes(range(256)) * 98304, "config.json": b"{}", "tokenizer.json": b"{}", "vocabulary.json": b"[]", "README.md": b"x" * 99}


class FakeHub(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.asked, self.headers_seen, self.stop_after, self.gate = [], [], None, threading.Event()
        threading.Thread(target=self.serve_forever, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.answer(False)

    def do_GET(self):
        self.answer(True)

    def answer(self, body):
        hub, path = self.server, self.path.split("?")[0]
        hub.headers_seen.append(dict(self.headers))
        if "/tree/" in path:
            return self.reply(json.dumps([{"type": "file", "path": n, "size": len(d), "oid": hashlib.sha1(d).hexdigest()}
                                          for n, d in FILES.items()]).encode(), body)
        if "/api/models/" in path:
            return self.reply(json.dumps({"id": "x/y", "sha": SHA, "siblings": []}).encode(), body)
        name = path.rsplit("/", 1)[1]
        data, start = FILES[name], 0
        if m := re.match(r"bytes=(\d+)-", self.headers.get("Range") or ""):
            start = int(m[1])
        if body:
            hub.asked.append((name, start))
        self.send_response(206 if start else 200)
        if start:
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        for k, v in {"X-Repo-Commit": SHA, "ETag": f'"{hashlib.sha1(data).hexdigest()}"', "Accept-Ranges": "bytes",
                     "Content-Length": len(data) - start}.items():
            self.send_header(k, str(v))
        self.end_headers()
        if not body:
            return
        if name == "model.bin" and hub.stop_after and not start:  # 途中まで送って、待たせる
            self.wfile.write(data[:hub.stop_after])
            self.wfile.flush()
            hub.gate.wait(20)
            return
        self.wfile.write(data[start:])

    def reply(self, data, body):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if body:
            self.wfile.write(data)


@pytest.fixture
def hub(tmp_path, monkeypatch):
    server = FakeHub()
    monkeypatch.setenv("HF_ENDPOINT", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.setenv("HF_TOKEN", "hf_secret")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_CACHE", str(tmp_path / "hub"))  # テスト側のプロセスは、もう読み込んでいる
    yield server
    server.gate.set()
    server.shutdown()
    server.server_close()


def until(match, seconds=30):
    end = time.monotonic() + seconds
    while not match():
        assert time.monotonic() < end, "来ない"
        time.sleep(0.05)


def test_download_with_progress(hub):
    assert not models.installed("large-v3")
    d = models.Downloader()
    assert d.state is None
    d.start("large-v3")
    until(lambda: d.state["status"] != "running")
    assert d.state == {"name": "large-v3", "status": "done", "done": sum(map(len, FILES.values())) - 99,
                       "total": sum(map(len, FILES.values())) - 99, "message": ""}
    assert models.installed("large-v3") and not models.installed("large-v3-turbo")
    assert "README.md" not in {n for n, _ in hub.asked}
    # 保存してあるログイン情報は送らない
    assert not any("authorization" in {k.lower() for k in h} for h in hub.headers_seen)


def test_cancel_leaves_nothing_behind(hub, tmp_path):
    """huggingface_hub は別のプロセスの続きを取らないので、途中のファイルは残しても使われない。"""
    blobs = tmp_path / "hub" / "models--Systran--faster-whisper-large-v3" / "blobs"
    blobs.mkdir(parents=True)
    (blobs / "0123.incomplete").write_bytes(b"x")  # 古い版の形。続きに使えるので、触らない
    (blobs / "0123.89abcdef.incomplete").write_bytes(b"x")  # 前に強制終了したときの残り
    hub.stop_after = 15_000_000
    d = models.Downloader()
    d.start("large-v3")
    with pytest.raises(EngineError, match="ダウンロードしています"):
        d.start("large-v3-turbo")
    until(lambda: d.state["done"] >= 10_000_000)
    assert len(list(blobs.glob("*.incomplete"))) == 2  # 古い版の形と、いま書いているもの
    d.cancel()
    assert d.state is None and not models.installed("large-v3")
    assert [f.name for f in blobs.glob("*.incomplete")] == ["0123.incomplete"]
    hub.stop_after = None
    d.start("large-v3")
    until(lambda: d.state["status"] != "running")
    assert d.state["status"] == "done" and models.installed("large-v3")


def test_the_total_is_known_from_the_start(hub):
    """小さいファイルだけを取り終えたときに、100% と出さない。"""
    real = sum(len(d) for n, d in FILES.items() if n != "README.md")

    def lines():
        out = subprocess.run([sys.executable, "-m", "livedub.models", "large-v3"], env={**os.environ, **models.CHILD_ENV},
                             capture_output=True, encoding="utf-8", timeout=60).stdout
        return [json.loads(x) for x in out.splitlines()]
    first = lines()
    assert {x["total"] for x in first} == {real} and first[-1]["done"] == real and first[-1]["status"] == "done"
    assert [x["done"] for x in first] == sorted(x["done"] for x in first)
    assert lines()[-1] == first[-1]  # 全部そろっているとき


def test_no_connection(hub, monkeypatch):
    monkeypatch.setenv("HF_ENDPOINT", "http://127.0.0.1:9")
    d = models.Downloader()
    d.start("large-v3")
    until(lambda: d.state["status"] != "running")
    assert d.state["status"] == "failed" and "つながりません" in d.state["message"]
    d.start("large-v3")  # すぐやり直せる
    d.close()
    assert d.state is None


def test_not_enough_space_or_unknown_name(hub, monkeypatch):
    d = models.Downloader()
    with pytest.raises(EngineError, match="選べないモデル"):
        d.start("someone/else")
    monkeypatch.setattr(models, "free_bytes", lambda: 10**9)
    with pytest.raises(EngineError, match="空きが足りません"):
        d.start("large-v3")
    assert d.state is None and hub.asked == []


@pytest.fixture
def client(config, tmp_path, monkeypatch):
    config.data["app"]["data_dir"] = str(tmp_path)
    have = {"large-v3"}
    monkeypatch.setattr(models, "installed", lambda name, engine: name in have)
    made = []

    def make(c):
        asr = FakeAsr()
        asr.model, asr.closed = c["asr"]["model"], False
        asr.close = lambda: setattr(asr, "closed", True)
        made.append(asr)
        return Engines(asr, FakeLlm(), FakeTts())
    manager = SessionManager(config, Hub().emit, make, lambda: lambda f: 0.0)
    with TestClient(create_app(config, manager), base_url="http://127.0.0.1") as c:
        c.have, c.made, c.manager = have, made, manager
        yield c


def test_models_from_the_screen(client, monkeypatch):
    r = client.get("/api/asr/models").json()
    assert r["current"] == "large-v3" and r["download"] is None
    assert [(m["name"], m["installed"]) for m in r["models"]] == [("large-v3", True), ("large-v3-turbo", False)]
    r = client.put("/api/settings", json={"asr.model": "large-v3-turbo"})
    assert r.status_code == 400 and "ダウンロード" in r.json()["detail"]
    client.have.add("large-v3-turbo")
    assert client.put("/api/settings", json={"asr.model": "large-v3-turbo"}).json()["asr.model"] == "large-v3-turbo"
    assert client.put("/api/settings", json={"asr.model": "tiny"}).status_code == 400
    started = []
    monkeypatch.setattr(models.Downloader, "start", lambda self, name: started.append(name))
    assert client.post("/api/asr/download", json={"name": "large-v3"}).status_code == 200 and started == ["large-v3"]
    assert client.post("/api/asr/download/cancel").json()["download"] is None


def test_the_new_model_is_used_from_the_next_start(client):
    m, body = client.manager, {"source": "process_exclude", "name": "全部", "mute": True}

    def run_once():
        client.post("/api/session/start", json=body)
        until(lambda: m.state == "running")
        used = m._engines.asr
        client.post("/api/session/stop")
        until(lambda: m.state == "stopped" and not m._thread.is_alive())
        return used
    first = run_once()
    assert run_once() is first
    client.have.add("large-v3-turbo")
    client.put("/api/settings", json={"asr.model": "large-v3-turbo"})
    second = run_once()
    assert second.model == "large-v3-turbo" and first.closed and not second.closed


def test_what_is_ready(client, monkeypatch):
    gpu = [CheckItem("GPU", "機種", "ok", "RTX 5090"), CheckItem("GPU", "cuBLAS", "fail", "読めません", "入れ直してください")]
    monkeypatch.setattr("livedub.api.routes.check_gpu", lambda c: gpu)
    r = client.get("/api/setup").json()
    assert r["gpu"] == {"ok": False, "detail": "読めません", "fix": "入れ直してください"} and r["asr"]["current"] == "large-v3"
    gpu.pop()
    assert client.get("/api/setup").json()["gpu"] == {"ok": True, "detail": "RTX 5090", "fix": ""}


@pytest.mark.parametrize("platform,setting,expected", [
    ("win32", "auto", "faster_whisper"), ("darwin", "auto", "mlx_whisper"),
    ("darwin", "faster_whisper", "faster_whisper"), ("win32", "mlx_whisper", "mlx_whisper"),
])
def test_asr_engine_is_chosen_by_the_machine(monkeypatch, platform, setting, expected):
    monkeypatch.setattr("sys.platform", platform)
    assert asr_engine({"engine": setting}) == expected


def test_each_engine_reads_its_own_files(monkeypatch, tmp_path):
    """同じ large-v3-turbo でも、Mac と Windows では別のファイル。片方だけでは「入っている」にしない。"""
    from huggingface_hub import constants
    from huggingface_hub.file_download import repo_folder_name

    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
    monkeypatch.setattr("huggingface_hub._snapshot_download.constants.HF_HUB_CACHE", str(tmp_path))
    repo = tmp_path / repo_folder_name(repo_id=models.CHOICES["mlx_whisper"]["large-v3-turbo"].repo, repo_type="model")
    (repo / "refs").mkdir(parents=True)
    (repo / "refs" / "main").write_text(SHA)
    files = repo / "snapshots" / SHA
    files.mkdir(parents=True)
    (files / "config.json").write_text("{}")
    assert not models.installed("large-v3-turbo", "mlx_whisper")
    (files / "weights.safetensors").write_bytes(b"x")
    assert models.installed("large-v3-turbo", "mlx_whisper")
    assert not models.installed("large-v3-turbo", "faster_whisper")
    assert models.CHOICES["mlx_whisper"].keys() == models.CHOICES["faster_whisper"].keys()
