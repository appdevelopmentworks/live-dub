"""セッションの開始・終了。同時に動かすのは1つだけで、エンジンは次のセッションでも使い回す。"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..clock import Clock
from ..config import Config
from ..engines import Engines, create_engines
from ..engines.base import EngineError
from ..pipeline.runner import AudioSource, Session
from ..playback import MutePlayer, Player, SoundPlayer
from ..sources.file import FileSource, read_audio
from ..sources.live import LiveSource
from ..store import Store

log = logging.getLogger(__name__)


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
        self._store: Store | None = None
        self._session: Session | None = None
        self._thread: threading.Thread | None = None
        self._stopping = False
        self.live: LiveSource | None = None  # アプリの音を待っている、または受け取っている入力
        self.state = "stopped"  # stopped | preparing | running
        self.gpu_lock = threading.Lock()  # 疎通確認とモデルの読み込みを重ねない

    @property
    def store(self) -> Store:
        with self._lock:
            if self._store is None:
                self._store = Store(self._config.data_dir / "livedub.sqlite")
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
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise Busy("もう動いています")
            self.state, self._stopping, self._session, self.live = "preparing", False, None, live
            self._thread = threading.Thread(target=self._run, args=(make_source, mute), daemon=True)
            self._thread.start()

    def _run(self, make_source: Callable[[], AudioSource], mute: bool) -> None:
        player: Player | None = None
        source: AudioSource | None = None
        try:
            self._emit({"type": "session", "state": "preparing"})
            source = make_source()
            clock = Clock()
            player = MutePlayer(clock) if mute else SoundPlayer(clock, self._config["tts"]["output_device"])
            self._engines = self._engines or self._make_engines(self._config)
            session = Session(self._config, self._engines, source, self._make_vad(), player, self.store, clock, self._emit)
            with self.gpu_lock:
                session.prepare()
            with self._lock:
                if self._stopping:
                    return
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
            self._emit({"type": "session", "state": "stopped"})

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

    def skip(self) -> None:
        self._running().skip()

    def close(self) -> None:
        """サーバーが終わるとき。"""
        try:
            self.stop()
        except Busy:
            pass
        if self._thread:
            self._thread.join(5)
        if self._engines and not (self._thread and self._thread.is_alive()):
            self._engines.close()
