"""読み上げた音声の保存と、1本の WAV への書き出し（docs/pipeline.md §8.3）。"""

from __future__ import annotations

import logging
import queue
import struct
import threading
import wave
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .exports import ExportError, session_file
from .store import Store

log = logging.getLogger(__name__)


def session_dir(config: Config, session_id: int) -> Path:
    return config.data_dir / "sessions" / str(session_id)


def sentence_file(folder: Path, utterance_id: int) -> Path:
    return folder / f"{utterance_id:06d}.wav"


class VoiceRecorder:
    """専用のスレッドで書く。add はすぐ返るので、読み上げを待たせない。"""

    def __init__(self, folder: Path, on_error: Callable[[str], None]):
        self._folder, self._on_error = folder, on_error
        self.saved = 0
        self._failed = False
        self._queue: queue.Queue[tuple[int, bytes] | None] = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="voice", daemon=True)
        self._thread.start()

    def add(self, utterance_id: int, wav: bytes) -> None:
        self._queue.put((utterance_id, wav))

    def close(self) -> None:
        """残りを書き終えるまで待つ。"""
        self._queue.put(None)
        self._thread.join()

    def _run(self) -> None:
        while (item := self._queue.get()) is not None:
            utterance_id, wav = item
            try:
                self._folder.mkdir(parents=True, exist_ok=True)
                sentence_file(self._folder, utterance_id).write_bytes(wav)
                self.saved += 1
            except OSError as e:
                log.warning("読み上げの音声を保存できません: %s", e)
                if not self._failed:  # 知らせるのは1回だけ。次の文からも保存は試す
                    self._failed = True
                    self._on_error(f"読み上げの音声を保存できません（読み上げは続けます）: {e}")


@dataclass(frozen=True)
class Exported:
    path: Path
    sec: float
    sentences: int
    missing: int  # 読み上げたのに、音声のファイルがないか壊れている文


def _read(path: Path) -> tuple[tuple[int, int, int], bytes] | None:
    try:
        with wave.open(str(path)) as w:
            return (w.getnchannels(), w.getsampwidth(), w.getframerate()), w.readframes(w.getnframes())
    except (OSError, EOFError, wave.Error):
        return None


def export_voice(config: Config, store: Store, session_id: int | None = None) -> Exported:
    """読み上げた時刻どおりに並べ、間を無音で埋める。0 秒はセッションの始まり。id を省くと、いちばん新しいセッション。"""
    session = store.session(session_id)
    if session is None:
        raise ExportError("セッションの記録がありません")
    folder = session_dir(config, session["id"])
    rows = sorted((r for r in store.utterances(session["id"]) if r["play_start_ms"] is not None),
                  key=lambda r: r["play_start_ms"])
    files = [(r, sentence_file(folder / "tts", r["id"])) for r in rows]
    form = next((sound[0] for _, path in files if (sound := _read(path))), None)
    if form is None:
        raise ExportError(f"セッション {session['id']} には、保存した読み上げの音声がありません")
    out = session_file(config, session, ".wav")
    part = out.with_name(out.name + ".part")
    try:
        with part.open("wb") as f:
            sec, placed = _join(f, form, files, config["voice"]["cut_tolerance_ms"])
        part.replace(out)
    except (OSError, struct.error, wave.Error) as e:  # struct.error は、WAV に入る大きさ（4GB）を超えたとき
        raise ExportError(f"1本の WAV に書き出せません: {e}") from e
    finally:
        with suppress(OSError):
            part.unlink(missing_ok=True)
    return Exported(out, sec, placed, len(files) - placed)


def _join(f, form: tuple[int, int, int], files: list, tolerance_ms: float) -> tuple[float, int]:
    size, rate = form[0] * form[1], form[2]
    pos = placed = 0  # pos はここまでに書いたフレーム数
    with wave.open(f, "wb") as w:
        w.setnchannels(form[0])
        w.setsampwidth(form[1])
        w.setframerate(rate)
        for row, path in files:
            if (sound := _read(path)) is None:
                continue
            if sound[0] != form:
                raise ExportError("音声の形式が途中で変わっているので、1本にできません")
            data = sound[1]
            start = round(row["play_start_ms"] * rate / 1000)
            while pos < start:  # 長い無音でもメモリを使いすぎないよう、1秒ずつ書く
                n = min(rate, start - pos)
                w.writeframesraw(bytes(n * size))
                pos += n
            if row["play_end_ms"] is not None:  # 途中で止めた文は、聞こえた所までにする
                heard_ms = row["play_end_ms"] - row["play_start_ms"]
                if len(data) // size * 1000 / rate - heard_ms > tolerance_ms:
                    data = data[:round(heard_ms * rate / 1000) * size]
            w.writeframesraw(data)
            pos += len(data) // size
            placed += 1
    return pos / rate, placed
