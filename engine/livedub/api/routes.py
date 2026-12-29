"""REST と WebSocket。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import __version__
from ..check import run_checks, to_json
from ..config import Config
from .hub import Hub
from .sessions import Busy, SessionManager

# 画面の出どころ：開発時の Next.js（3000 番は他の開発と重なりやすいので 3410）と、組み込んだときの Tauri（Windows / Mac）
UI_ORIGINS = ["http://localhost:3410", "http://tauri.localhost", "tauri://localhost"]


class StartBody(BaseModel):
    file: str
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

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__}

    @app.get("/api/check")
    def check() -> dict[str, Any]:
        with manager.gpu_lock:
            return to_json(run_checks(config))

    @app.post("/api/session/start")
    def start(body: StartBody) -> dict[str, Any]:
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

    @app.websocket("/ws/events")
    async def events(ws: WebSocket) -> None:
        origin = ws.headers.get("origin")
        if origin is not None and origin not in UI_ORIGINS:
            await ws.close(1008)
            return
        await ws.accept()
        q = hub.subscribe()
        await ws.send_json({"type": "session", "state": manager.state})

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

    return app
