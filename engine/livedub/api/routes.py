"""REST と WebSocket。"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

import anyio
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import __version__, history
from ..check import run_checks, to_json
from ..config import Config, ConfigError
from ..engines.base import EngineError, EngineUnavailable
from ..exports import ExportError, downloads_dir, export_dir, write
from ..glossary import GlossaryError, parse_csv, term, to_csv
from ..services import list_models, status
from ..settings import EDITABLE, current
from ..sources.live import decode
from .control import Cue
from .hub import Hub
from .sessions import Busy, SessionManager

# 画面の出どころ：開発時の Next.js（3000 番は他の開発と重なりやすいので 3410）と、組み込んだときの Tauri（Windows / Mac）
UI_ORIGINS = ["http://localhost:3410", "http://tauri.localhost", "tauri://localhost"]


class TermBody(BaseModel):
    en: str
    ja: str
    note: str | None = None  # None なら、今のメモを残す
    instead_of: str = ""  # 英語を直すときの、直す前の語


class StartBody(BaseModel):
    source: Literal["file", "process_include", "process_exclude"] = "file"
    file: str = ""
    name: str = ""  # 取り込み元の名前（記録に残す）
    mute: bool = False


def create_app(config: Config, manager: SessionManager | None = None, hub: Hub | None = None) -> FastAPI:
    hub = hub or Hub()
    manager = manager or SessionManager(config, hub.emit)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        await asyncio.to_thread(manager.close)

    app = FastAPI(title="LiveDub engine", version=__version__, docs_url=None, redoc_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def reject_other_sites(request: Request, call_next: Callable) -> Any:
        """ブラウザで開いた他のサイトから、開始や停止をさせない（CORS は返事を隠すだけで、実行は止めない）。"""
        origin = request.headers.get("origin")
        if origin is not None and origin not in UI_ORIGINS:
            return JSONResponse({"detail": "この画面からは使えません"}, 403)
        return await call_next(request)

    app.add_middleware(CORSMiddleware, allow_origins=UI_ORIGINS, allow_methods=["*"], allow_headers=["*"])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    def act(action: Callable[[], None]) -> dict[str, Any]:
        try:
            action()
        except Busy as e:
            raise HTTPException(409, str(e)) from e
        return {"ok": True}

    def models() -> list[dict[str, Any]]:
        try:
            return [asdict(m) for m in list_models(config)]
        except EngineError as e:
            raise HTTPException(503, str(e)) from e

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__}

    @app.get("/api/check")
    def check() -> dict[str, Any]:
        with manager.gpu_lock:
            return to_json(run_checks(config))

    @app.post("/api/session/start")
    def start(body: StartBody) -> dict[str, Any]:
        if body.source != "file":
            return act(lambda: manager.start_live(body.source, body.name, body.mute))
        path = Path(body.file.strip().strip('"'))  # エクスプローラーの「パスのコピー」は引用符が付く
        if not path.is_file():
            raise HTTPException(400, f"ファイルがありません: {path}")
        return act(lambda: manager.start_file(path, body.mute))

    @app.post("/api/session/stop")
    def stop() -> dict[str, Any]:
        return act(manager.stop)

    @app.post("/api/speak/pause")
    def pause() -> dict[str, Any]:
        return act(manager.pause)

    @app.post("/api/speak/resume")
    def resume() -> dict[str, Any]:
        return act(manager.resume)

    @app.post("/api/speak/skip")
    def skip() -> dict[str, Any]:
        return act(manager.skip)

    @app.get("/api/duck")
    def duck() -> dict[str, Any]:
        """元の音を下げる設定の初期値（画面のつまみに使う）。"""
        return {k: config["duck"][k] for k in ("enabled", "level")}

    @app.get("/api/services")
    def services() -> dict[str, Any]:
        """Ollama と AivisSpeech が動いているか。起動するのは Rust（docs/architecture.md §3）。"""
        return config["services"] | {"items": status(config)}

    @app.get("/api/settings")
    def settings() -> dict[str, Any]:
        return current(config) | {"downloads_dir": str(downloads_dir())}  # export.dir が空のときの書き出し先

    @app.put("/api/settings")
    def change_settings(body: dict[str, Any]) -> dict[str, Any]:
        if unknown := set(body) - set(EDITABLE):
            raise HTTPException(400, f"変えられない設定です: {'、'.join(sorted(unknown))}")
        if "llm.model" in body and body["llm.model"] not in [m["name"] for m in models()]:
            raise HTTPException(400, f"使えないモデルです: {body['llm.model']}")
        folder = body.get("export.dir")
        if folder and isinstance(folder, str) and not (Path(folder).is_absolute() and Path(folder).is_dir()):
            raise HTTPException(400, f"フォルダーがありません: {folder}")
        try:
            manager.change_settings(body)
        except ConfigError as e:
            raise HTTPException(400, str(e)) from e
        return settings()

    @app.get("/api/llm/models")
    def llm_models() -> dict[str, Any]:
        return {"current": config["llm"]["model"], "models": models()}

    @app.post("/api/llm/try")
    def try_llm() -> dict[str, Any]:
        try:
            return manager.try_llm()
        except Busy as e:
            raise HTTPException(409, str(e)) from e
        except EngineUnavailable as e:
            raise HTTPException(503, str(e)) from e
        except EngineError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/sessions/{session_id}/voice")
    def voice(session_id: int) -> dict[str, Any]:
        """保存した読み上げを、1本の WAV にする。"""
        try:
            r = manager.export_voice(session_id)
        except Busy as e:
            raise HTTPException(409, str(e)) from e
        except ExportError as e:
            raise HTTPException(400, str(e)) from e
        return asdict(r) | {"path": str(r.path)}

    @app.get("/api/sessions")
    def session_list() -> list[dict[str, Any]]:
        return history.sessions(config, manager.store)

    @app.get("/api/sessions/{session_id}")
    def session_lines(session_id: int) -> list[dict[str, Any]]:
        try:
            return history.lines(manager.store, session_id)
        except ExportError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/api/sessions/{session_id}/export")
    def export(session_id: int, format: str) -> dict[str, Any]:
        """字幕を、書き出し先のフォルダーに作る。"""
        try:
            return {"path": str(history.export_subtitles(config, manager.store, session_id, format))}
        except ExportError as e:
            raise HTTPException(400, str(e)) from e

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: int) -> dict[str, Any]:
        try:
            return act(lambda: manager.delete_session(session_id))
        except ExportError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/glossary")
    def glossary() -> list[dict[str, str]]:
        return manager.glossary()

    @app.put("/api/glossary")
    def put_term(body: TermBody) -> list[dict[str, str]]:
        """1語を足すか、直す。"""
        try:
            new = term(body.en, body.ja, body.note)
        except GlossaryError as e:
            raise HTTPException(400, str(e)) from e
        if body.note is None:
            same = (new["en"].lower(), body.instead_of.lower())
            new["note"] = next((t["note"] for t in manager.glossary() if t["en"].lower() in same), "")
        manager.put_terms([new], body.instead_of)
        return manager.glossary()

    @app.delete("/api/glossary")
    def delete_term(en: str) -> list[dict[str, str]]:
        manager.delete_term(en)
        return manager.glossary()

    @app.post("/api/glossary/import")
    async def import_glossary(request: Request) -> dict[str, Any]:
        """CSV の中身をそのまま受け取る。同じ英語があれば書き換え、ほかの語は残す。"""
        try:
            terms, skipped = parse_csv(await request.body())
        except GlossaryError as e:
            raise HTTPException(400, str(e)) from e
        added = await asyncio.to_thread(manager.put_terms, terms)
        return {"added": added, "changed": len({t["en"].lower() for t in terms}) - added, "skipped": skipped}

    @app.post("/api/glossary/export")
    def export_glossary() -> dict[str, Any]:
        try:
            return {"path": str(write(export_dir(config) / "LiveDub_用語集.csv", to_csv(manager.glossary())))}
        except ExportError as e:
            raise HTTPException(400, str(e)) from e

    @app.websocket("/ws/events")
    async def events(ws: WebSocket) -> None:
        origin = ws.headers.get("origin")
        if origin is not None and origin not in UI_ORIGINS:
            await ws.close(1008)
            return
        await ws.accept()
        q = hub.subscribe()
        await ws.send_json({"type": "session", "state": manager.state})
        if voice := manager.voice:
            await ws.send_json(voice)

        async def send(scope: anyio.CancelScope) -> None:
            try:
                while True:
                    await ws.send_json(await q.get())
            except WebSocketDisconnect:
                scope.cancel()

        try:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(send, tasks.cancel_scope)
                async for _ in ws.iter_text():  # 画面からは何も送らない。切れたら抜ける
                    pass
                tasks.cancel_scope.cancel()
        finally:
            hub.unsubscribe(q)

    @app.websocket("/ws/control")
    async def control(ws: WebSocket) -> None:
        """読み上げの開始・終了を Rust に知らせる。切れたら、Rust は元の音量に戻す（docs/architecture.md §4.2）。"""
        q = hub.subscribe()  # 状態を見る前に聞き始める（間に起きた終了を取りこぼさない）
        try:
            if ws.headers.get("origin") is not None or manager.live is None:
                await ws.close(1008)
                return
            await ws.accept()
            await ws.send_json(config["duck"] | {"engine_pid": os.getpid()})

            async def send(scope: anyio.CancelScope) -> None:
                cue = Cue()
                try:
                    while (event := await q.get()) != {"type": "session", "state": "stopped"}:
                        if (message := cue.feed(event)) is not None:
                            await ws.send_json(message)
                    await ws.close()
                except WebSocketDisconnect:
                    pass
                scope.cancel()

            async with anyio.create_task_group() as tasks:
                tasks.start_soon(send, tasks.cancel_scope)
                async for _ in ws.iter_text():  # Rust からは何も送らない。切れたら抜ける
                    pass
                tasks.cancel_scope.cancel()
        finally:
            hub.unsubscribe(q)

    @app.websocket("/ws/audio")
    async def audio(ws: WebSocket) -> None:
        """Rust が録ったアプリの音を受け取る（docs/architecture.md §4.1）。"""
        source = manager.live
        # ブラウザからの接続には必ず Origin が付く。音を送ってよいのは Rust だけ
        if ws.headers.get("origin") is not None or source is None or not source.attach():
            await ws.close(1008)
            return
        await ws.accept()
        try:
            await ws.send_json(source.hello())
            while not source.stopped:
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    if not source.stopped:
                        hub.emit({"type": "error", "message": "アプリの音の取り込みが切れました"})
                    break
                if (data := message.get("bytes")) is not None:
                    source.feed(*decode(data))
                    continue
                note = json.loads(message["text"])
                if note["type"] == "clock":
                    await ws.send_json({"clock_us": time.perf_counter_ns() // 1000})
                else:  # end（アプリが終わった）か error（録れなくなった）
                    hub.emit({"type": "error", "message": note["message"]})
                    break
            else:
                await ws.close()
        finally:
            source.stop()

    return app
