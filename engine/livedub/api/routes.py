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

from .. import __version__, history, measure, models
from ..check import check_gpu, run_checks, to_json
from ..config import Config, ConfigError
from ..engines import asr_engine
from ..engines.base import EngineError, EngineUnavailable, TtsStyle, pick_style
from ..exports import ExportError, downloads_dir, export_dir, write
from ..glossary import GlossaryError, parse_csv, term, to_csv
from ..playback import output_devices
from ..services import list_models, list_styles, status
from ..settings import check_value, current, ranges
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


class PreviewBody(BaseModel):
    fastest: bool = False  # 「最大の速さ」で読む


class ModelBody(BaseModel):
    name: str


class RatingBody(BaseModel):
    utterance_id: int
    translations: list[int]  # 言葉が同じ訳には、まとめて同じ点を付ける
    score: int


class ListenBody(BaseModel):
    index: int
    speed: float


class HeardBody(ListenBody):
    result: str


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

    def llm_list() -> list[dict[str, Any]]:
        try:
            return [asdict(m) for m in list_models(config)]
        except EngineError as e:
            raise HTTPException(503, str(e)) from e

    def attempt(action: Callable[[], Any]) -> Any:
        """停止している間だけできる、エンジンを試す操作。"""
        try:
            return action()
        except Busy as e:
            raise HTTPException(409, str(e)) from e
        except EngineUnavailable as e:
            raise HTTPException(503, str(e)) from e
        except EngineError as e:
            raise HTTPException(400, str(e)) from e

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

    @app.post("/api/speak/toggle")
    def toggle() -> dict[str, Any]:
        """一時停止と再開を切り替える（ショートカットを受けた Rust が呼ぶ）。"""
        return act(manager.toggle_pause)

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
        # downloads_dir は、export.dir が空のときの書き出し先
        return current(config) | {"downloads_dir": str(downloads_dir()), "ranges": ranges(config)}

    @app.put("/api/settings")
    def change_settings(body: dict[str, Any]) -> dict[str, Any]:
        try:
            for key, value in body.items():
                check_value(key, value)
        except ConfigError as e:
            raise HTTPException(400, str(e)) from e
        if "tts.speaker_name" in body or "tts.style_name" in body:
            speaker, style = (body.get(f"tts.{k}", config["tts"][k]) for k in ("speaker_name", "style_name"))
            attempt(lambda: pick_style(list_styles(config), speaker, style))
        if (device := body.get("tts.output_device")) and device not in output_devices():
            raise HTTPException(400, f"音の出力先「{device}」が見つかりません")
        if "llm.model" in body and body["llm.model"] not in [m["name"] for m in llm_list()]:
            raise HTTPException(400, f"使えないモデルです: {body['llm.model']}")
        if "asr.model" in body and not models.installed(body["asr.model"], asr_engine(config["asr"])):
            raise HTTPException(400, f"モデル {body['asr.model']} は、先にダウンロードしてください")
        folder = body.get("export.dir")
        if folder and isinstance(folder, str) and not (Path(folder).is_absolute() and Path(folder).is_dir()):
            raise HTTPException(400, f"フォルダーがありません: {folder}")
        try:
            manager.change_settings(body)
        except ConfigError as e:
            raise HTTPException(400, str(e)) from e
        return settings()

    @app.get("/api/setup")
    def setup() -> dict[str, Any]:
        """始めるのに要るもののうち、GPU と文字起こしのモデル（ほかは services、llm/models、tts/speakers）。"""
        items = check_gpu(config)
        bad = next((i for i in items if i.status == "fail"), None)
        return {"gpu": {"ok": bad is None, "detail": (bad or items[0]).detail, "fix": bad.fix if bad else ""}, "asr": asr_models()}

    @app.get("/api/asr/models")
    def asr_models() -> dict[str, Any]:
        return models.view(config, manager.downloader)

    @app.post("/api/asr/download")
    def download_model(body: ModelBody) -> dict[str, Any]:
        """Hugging Face から取る。すぐ返り、進み具合は asr/models で見る。"""
        attempt(lambda: manager.downloader.start(body.name))
        return asr_models()

    @app.post("/api/asr/download/cancel")
    def cancel_download() -> dict[str, Any]:
        manager.downloader.cancel()
        return asr_models()

    @app.get("/api/llm/models")
    def llm_models() -> dict[str, Any]:
        return {"current": config["llm"]["model"], "models": llm_list()}

    @app.post("/api/llm/try")
    def try_llm() -> dict[str, Any]:
        return attempt(manager.try_llm)

    @app.get("/api/tts/speakers")
    def speakers() -> dict[str, Any]:
        """選べる声と、いま使う声（選んだ声が消えていたら null）。"""
        found, tts = attempt(lambda: list_styles(config)), config["tts"]

        def names(s: TtsStyle) -> dict[str, str]:
            return {"speaker_name": s.speaker_name, "style_name": s.style_name}
        try:
            now = names(pick_style(found, tts["speaker_name"], tts["style_name"]))
        except EngineError:
            now = None
        return {"current": now, "voices": [names(s) for s in found]}

    @app.get("/api/tts/devices")
    def devices() -> dict[str, Any]:
        return {"current": config["tts"]["output_device"], "devices": output_devices()}

    @app.post("/api/tts/preview")
    def preview(body: PreviewBody) -> dict[str, Any]:
        """選んだ声で試しに読む。読み終わったら返る。"""
        attempt(lambda: manager.preview_voice(body.fastest))
        return {"ok": True}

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

    def found(action: Callable[[], Any], status: int = 404) -> Any:
        try:
            return action()
        except Busy as e:
            raise HTTPException(409, str(e)) from e
        except ExportError as e:
            raise HTTPException(status, str(e)) from e

    @app.get("/api/sessions/{session_id}/measure")
    def session_measure(session_id: int) -> dict[str, Any]:
        """遅れの集計（M1）。"""
        return found(lambda: measure.view(config, manager.store, session_id))

    @app.post("/api/sessions/{session_id}/times")
    def times(session_id: int) -> dict[str, Any]:
        """文ごとの全時刻を、CSV で書き出し先のフォルダーに作る。"""
        return {"path": str(found(lambda: measure.export_times(config, manager.store, session_id), 400))}

    def rating(session_id: int) -> dict[str, Any]:
        manager.require_finished(session_id, "評価できません")
        return measure.rating(config, manager.store, session_id)

    @app.get("/api/sessions/{session_id}/ratings")
    def ratings(session_id: int) -> dict[str, Any]:
        """訳の評価（M5）。"""
        return found(lambda: rating(session_id))

    @app.put("/api/sessions/{session_id}/ratings")
    def rate(session_id: int, body: RatingBody) -> dict[str, Any]:
        found(lambda: measure.rate(config, manager.store, session_id, body.utterance_id, body.translations, body.score), 400)
        return found(lambda: rating(session_id))

    def voice_now() -> tuple[str, str]:
        tts = config["tts"]
        s = attempt(lambda: pick_style(list_styles(config), tts["speaker_name"], tts["style_name"]))
        return s.speaker_name, s.style_name

    @app.get("/api/listening")
    def listening() -> dict[str, Any]:
        """いまの声での、読む速さの評価（M6）。"""
        return measure.listening(config, manager.store, voice_now())

    @app.post("/api/listening/play")
    def listen(body: ListenBody) -> dict[str, Any]:
        """読み終わったら返る。"""
        text = found(lambda: measure.listen_sentence(config, body.index, body.speed), 400)
        attempt(lambda: manager.say(text, body.speed))
        return {"ok": True}

    @app.put("/api/listening")
    def heard(body: HeardBody) -> dict[str, Any]:
        voice = voice_now()
        found(lambda: measure.heard(config, manager.store, voice, body.index, body.speed, body.result), 400)
        return measure.listening(config, manager.store, voice)

    @app.delete("/api/listening")
    def forget_heard() -> dict[str, Any]:
        voice = voice_now()
        measure.forget_heard(manager.store, voice)
        return measure.listening(config, manager.store, voice)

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
        await ws.send_json({"type": "paused", "paused": manager.paused})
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
