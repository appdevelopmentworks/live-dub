"""REST。"""

from __future__ import annotations

import threading
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware

from .. import __version__
from ..check import run_checks, to_json
from ..config import Config

# 画面の出どころ：開発時の Next.js（3000 番は他の開発と重なりやすいので 3410）と、組み込んだときの Tauri（Windows / Mac）
UI_ORIGINS = ["http://localhost:3410", "http://tauri.localhost", "tauri://localhost"]


def create_app(config: Config) -> FastAPI:
    app = FastAPI(title="LiveDub engine", version=__version__, docs_url=None, redoc_url=None)
    app.add_middleware(CORSMiddleware, allow_origins=UI_ORIGINS, allow_methods=["*"], allow_headers=["*"])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    check_lock = threading.Lock()  # GPU にモデルを二重に載せない

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__}

    @app.get("/api/check")
    def check() -> dict[str, Any]:
        with check_lock:
            return to_json(run_checks(config))

    return app
