"""セッションの開始・終了。同時に動かすのは1つだけで、エンジンは次のセッションでも使い回す。"""

from __future__ import annotations

import copy
import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import replace
from pathlib import Path
from typing import Any

from ..clock import Clock
from .. import history
from ..config import Config, set_value
from ..engines import Engines, asr_engine, create_engines
from ..engines.base import EngineError, pick_style
from ..models import Downloader
from ..pipeline.runner import AudioSource, Session
from ..pipeline.translate import budget_chars, build_messages, clean_output
from ..playback import MutePlayer, Player, SoundPlayer
from ..recording import Exported, export_voice
from ..sources.file import FileSource, read_audio
from ..settings import LIVE_TTS
from ..sources.live import LiveSource
from ..store import Store, open_store

log = logging.getLogger(__name__)


# モデルを差し替えたときに試す文（話し言葉、長い文、数字と専門用語）
TRY_SENTENCES = (
    "All right, so let's take a quick look at how this actually works.",
    "You won't even have to enter your credit card, and you'll be able to set up your account in less than 10 seconds.",
    "In 2025, about 40 percent of the training time was spent on fine-tuning the attention layers.",
)
TRY_SPEECH = "こんにちは。この声と速さで、英語の動画を日本語で読み上げます。"


class Busy(RuntimeError):
    """もう動いている、または動いていない。"""


def default_vad() -> Callable[..., float]:
    from ..pipeline.vad import SileroVad

    return SileroVad()


class SessionManager:
    def __init__(self, config: Config, emit: Callable[[dict[str, Any]], None],
                 make_engines: Callable[[Config], Engines] = create_engines,
                 make_vad: Callable[[], Callable[..., float]] = default_vad):
        self._config, self._emit, self._make_engines, self._make_vad = config, emit, make_engines, make_vad
        self._lock = threading.Lock()
        self._engines: Engines | None = None
        self._made_with = ("", "")  # _engines の、文字起こしと翻訳のモデル
        self._store: Store | None = None
        self._session: Session | None = None
        self._thread: threading.Thread | None = None
        self._stopping = self._trying = False
        self._old_models: set[str] = set()  # 設定を変える前の翻訳モデル（載ったままかもしれない）
        self.voice: dict[str, Any] | None = None  # 直前のセッションで保存した読み上げの音声（画面への知らせと同じ形）
        self._export_lock = threading.Lock()
        self.live: LiveSource | None = None  # アプリの音を待っている、または受け取っている入力
        self.state = "stopped"  # stopped | preparing | running
        self.downloader = Downloader(asr_engine(config["asr"]))
        self.gpu_lock = threading.Lock()  # 疎通確認とモデルの読み込みを重ねない

    @property
    def store(self) -> Store:
        with self._lock:
            if self._store is None:
                self._store = open_store(self._config)
            return self._store

    def start_file(self, path: Path, mute: bool) -> None:
        self._start(lambda: FileSource(read_audio(path), path.name, self._config["capture"]["frame_ms"]), None, mute)

    def start_live(self, kind: str, name: str, mute: bool) -> None:
        """アプリの音を使う。このあと /ws/audio に音が届く。"""
        def notify(ok: bool, message: str) -> None:
            self._emit({"type": "status", "engine": "capture", "ok": ok, "message": message})
        live = LiveSource(kind, name, self._config["capture"], notify)
        self._start(lambda: live, live, mute)

    def _start(self, make_source: Callable[[], AudioSource], live: LiveSource | None, mute: bool) -> None:
        """すぐ返る。準備と実行の様子は events で知らせる。"""
        _ = self.store  # 用語集を読み込んでから、設定を写す
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise Busy("もう動いています")
            if self._trying:
                raise Busy("翻訳モデルか声を試しています。終わってから始めてください")
            config = Config(copy.deepcopy(self._config.data))  # 途中で設定を変えても、効くのは次の開始から
            self.state, self._stopping, self._session, self.live = "preparing", False, None, live
            self.voice = None
            self._thread = threading.Thread(target=self._run, args=(make_source, mute, config), daemon=True)
            self._thread.start()

    def _run(self, make_source: Callable[[], AudioSource], mute: bool, config: Config) -> None:
        player: Player | None = None
        source: AudioSource | None = None
        session: Session | None = None
        try:
            self._emit({"type": "session", "state": "preparing"})
            source = make_source()
            clock = Clock()
            player = MutePlayer(clock) if mute else SoundPlayer(clock, config["tts"]["output_device"])
            self._engines = self._engines_for(config)
            session = Session(config, self._engines, source, self._make_vad(), player, self.store, clock, self._emit)
            with self.gpu_lock:
                self._drop_old_models(self._engines, config)
                session.prepare()
            with self._lock:
                if self._stopping:
                    return
                session.change_tts(self._live_tts())  # 準備の間に変えた分
                self._session, self.state = session, "running"
            session.run()
        except EngineError as e:
            self._emit({"type": "error", "message": str(e)})
        except Exception as e:
            log.exception("セッションが落ちました")
            self._emit({"type": "error", "message": f"処理が止まりました: {e}"})
        finally:
            if source:
                source.stop()  # アプリの音を送ってきている接続も、これで切れる
            if player:
                player.close()
            with self._lock:
                self._session, self.state, self.live = None, "stopped", None
                if session and session.saved_voices:
                    self.voice = {"type": "voice", "session": session.id, "count": session.saved_voices}
                voice = self.voice
            if voice:
                self._emit(voice)
            self._emit({"type": "session", "state": "stopped"})

    def _engines_for(self, config: Config) -> Engines:
        """前のセッションのエンジンを使い回す。モデルが変わっていれば、変わったものだけ作り直す。"""
        want = (config["asr"]["model"], config["llm"]["model"])
        if self._engines is None or self._made_with != want:
            old, made = self._engines, self._make_engines(config)
            if old is not None:
                changed = {k: getattr(made, k) for k, a, b in zip(("asr", "llm"), self._made_with, want, strict=True) if a != b}
                for k in ("asr", "llm", "tts"):
                    getattr(old if k in changed else made, k).close()  # 使わなくなったほうを閉じる
                made = replace(old, **changed)
            self._engines, self._made_with = made, want
        return self._engines

    def _drop_old_models(self, engines: Engines, config: Config) -> None:
        """前の翻訳モデルを GPU から降ろす。Ollama が落ちているなら、降ろすものはない。"""
        with self._lock:
            old, self._old_models = self._old_models - {config["llm"]["model"]}, set()
        if old:
            with suppress(EngineError):
                engines.llm.drop(old, config["bench"]["load_timeout_sec"])

    def change_settings(self, values: dict[str, Any]) -> None:
        """設定を変えて保存する。1つでも変えられないものがあれば、どれも変えない。"""
        trial = copy.deepcopy(self._config.data)
        for key, value in values.items():
            set_value(trial, key, value)
        store = self.store
        with self._lock:
            if trial["llm"]["model"] != self._config["llm"]["model"]:
                self._old_models.add(self._config["llm"]["model"])
            for key, value in values.items():
                store.save_setting(key, value)
                set_value(self._config.data, key, value)
            if self._session and any(key in values for key in (f"tts.{name}" for name in LIVE_TTS)):
                self._session.change_tts(self._live_tts())

    def _live_tts(self) -> dict[str, Any]:
        return {name: self._config["tts"][name] for name in LIVE_TTS}

    @contextmanager
    def _trial(self) -> Iterator[tuple[Config, Engines]]:
        """停止している間だけ、いまの設定でエンジンを作って試す。"""
        _ = self.store  # 用語集を読み込んでから、設定を写す
        with self._lock:
            if self._trying or (self._thread and self._thread.is_alive()):
                raise Busy("動いている間は試せません。停止してから試してください")
            self._trying = True
            config = Config(copy.deepcopy(self._config.data))
        engines = None
        try:
            engines = self._make_engines(config)
            yield config, engines
        finally:
            if engines:
                engines.close()
            with self._lock:
                self._trying = False

    def preview_voice(self, fastest: bool) -> None:
        """選んだ声と出力先で、決まった文を読む。"""
        tts = self._config["tts"]
        self.say(TRY_SPEECH, max(tts["base_speed"], tts["max_speed"]) if fastest else tts["base_speed"])

    def say(self, text: str, speed: float) -> None:
        """読み終わるまで待つ。"""
        with self._trial() as (config, engines):
            tts = config["tts"]
            style = pick_style(engines.tts.styles(), tts["speaker_name"], tts["style_name"])
            sound = engines.tts.synthesize(text, style.style_id, speed)
            player = SoundPlayer(Clock(), tts["output_device"])
            try:
                player.play(sound, lambda ms: None)
            finally:
                player.close()

    def try_llm(self) -> dict[str, Any]:
        """いまの翻訳モデルで、決まった文を訳してみる。"""
        with self._trial() as (config, engines):
            llm, results = config["llm"], []
            with self.gpu_lock:
                self._drop_old_models(engines, config)
                engines.llm.warm_up(config["bench"]["load_timeout_sec"])
                for en in TRY_SENTENCES:
                    sec = len(en.split()) / config["bench"]["en_words_per_sec"]
                    messages = build_messages(en, budget_chars(sec, config["tts"]["base_speed"], llm), llm,
                                              glossary=config.data.get("glossary", []))
                    start, ja, error = time.perf_counter(), "", ""
                    try:
                        ja = clean_output(engines.llm.generate(messages).text)
                        error = "" if ja else "訳が空でした"
                    except EngineError as e:
                        error = str(e)
                    results.append({"en": en, "ja": ja, "sec": time.perf_counter() - start, "error": error})
            return {"model": llm["model"], "results": results}

    def export_voice(self, session_id: int) -> Exported:
        self.require_finished(session_id, "書き出せません")
        with self._export_lock:
            return export_voice(self._config, self.store, session_id)

    def require_finished(self, session_id: int, what: str) -> None:
        with self._lock:
            if self._session and self._session.id == session_id:
                raise Busy(f"動いている間は{what}。停止してから試してください")

    def delete_session(self, session_id: int) -> None:
        self.require_finished(session_id, "消せません")
        with self._export_lock:
            history.delete(self._config, self.store, session_id)
        if self.voice and self.voice["session"] == session_id:
            self.voice = None

    def glossary(self) -> list[dict[str, str]]:
        return self.store.glossary()

    def put_terms(self, terms: list[dict[str, str]], instead_of: str = "") -> int:
        added = self.store.put_terms(terms, instead_of)
        self._config.data["glossary"] = self.store.glossary()
        return added

    def delete_term(self, en: str) -> None:
        self.store.delete_term(en)
        self._config.data["glossary"] = self.store.glossary()

    def _running(self) -> Session:
        with self._lock:
            if self._session is None:
                raise Busy("動いていません")
            return self._session

    def stop(self) -> None:
        with self._lock:
            if self.state == "stopped":
                raise Busy("動いていません")
            self._stopping, session = True, self._session
        if session:
            session.stop()

    def pause(self) -> None:
        self._running().pause()
        self._emit({"type": "paused", "paused": True})

    def resume(self) -> None:
        self._running().resume()
        self._emit({"type": "paused", "paused": False})

    @property
    def paused(self) -> bool:
        with self._lock:
            return self._session is not None and self._session.paused

    def toggle_pause(self) -> None:
        (self.resume if self.paused else self.pause)()

    def skip(self) -> None:
        self._running().skip()

    def close(self) -> None:
        """サーバーが終わるとき。"""
        self.downloader.close()
        try:
            self.stop()
        except Busy:
            pass
        if self._thread:
            self._thread.join(5)
        if self._engines and not (self._thread and self._thread.is_alive()):
            self._engines.close()
