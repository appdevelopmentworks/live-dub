"""読み上げの順番待ち（docs/pipeline.md §8、§9）。合成と再生を別のスレッドで動かし、次の文を先に作っておく。"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from typing import Any

from ..clock import Clock
from ..config import Config
from ..engines.base import EngineError, EngineUnavailable, TtsEngine, TtsResult, pick_style
from ..playback import Player
from ..store import Utterance
from .pacing import Pacer
from .trim import trim_silence

Notify = Callable[[str, Utterance], None]  # ("start" | "end" | "skipped" | "unspoken", 文)


class Gate:
    """落ちているエンジンを、決まった間隔でだけ試す。"""

    def __init__(self, clock: Clock, retry_sec: float, report: Callable[[bool, str], None]):
        self._clock, self._retry_ms, self._report = clock, retry_sec * 1000, report
        self._until: float | None = None

    def is_open(self) -> bool:
        return self._until is None or self._clock.now_ms() >= self._until

    def failed(self, message: str) -> None:
        first = self._until is None
        self._until = self._clock.now_ms() + self._retry_ms
        if first:
            self._report(False, message)

    def worked(self) -> None:
        if self._until is not None:
            self._until = None
            self._report(True, "")


class Speaker:
    def __init__(self, config: Config, tts: TtsEngine, player: Player, clock: Clock, pacer: Pacer, gate: Gate,
                 notify: Notify, on_error: Callable[[str], None], record: Callable[[Utterance, TtsResult], None]):
        self._cfg: dict[str, Any] = config["tts"]
        self._chars_per_sec = config["llm"]["ja_chars_per_sec"]
        self._tts, self._player, self._clock, self._pacer = tts, player, clock, pacer
        self._gate, self._notify, self._on_error, self._record = gate, notify, on_error, record
        self._cond = threading.Condition()
        self._waiting: deque[Utterance] = deque()  # 訳が済み、まだ合成していない文
        self._ready: deque[tuple[Utterance, TtsResult]] = deque()  # 合成が済み、再生を待つ文
        self._making: Utterance | None = None
        self._style_id: int | None = None
        self._closed = self._made_all = self._stopped = False
        self.paused = False
        self.speed: float = self._cfg["base_speed"]

    # ---- たまり

    def _estimate(self, u: Utterance) -> float:
        return len(u.ja_text) / (self._chars_per_sec * self.speed)

    def _ahead_sec(self) -> float:
        """次に合成する文の前に、読み上げが残っている秒数。"""
        return self._player.remaining_sec() + sum(s.audio_sec for _, s in self._ready)

    def backlog_sec(self) -> float:
        with self._cond:
            todo = [*([self._making] if self._making else []), *self._waiting]
            return self._ahead_sec() + sum(map(self._estimate, todo))

    # ---- 外からの操作

    def prepare(self) -> None:
        """話者を決め、1回合成して温める。"""
        self._tts.synthesize("準備ができました。", self._style(), self._cfg["base_speed"])

    def enqueue(self, u: Utterance) -> None:
        with self._cond:
            u.backlog_sec_at_enqueue = self.backlog_sec()
            if self._stopped:
                self._skip(u)
                return
            self._waiting.append(u)
            self._cond.notify_all()

    def finish(self) -> None:
        """もう文は来ない。残りを読み終えたら終わる。"""
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def stop(self) -> None:
        """読み上げをすぐやめる。残っている文と、これから来る文は飛ばす。"""
        with self._cond:
            self._stopped, self.paused = True, False
            for u in [*(u for u, _ in self._ready), *self._waiting]:
                self._skip(u)
            self._ready.clear()
            self._waiting.clear()
            self._cond.notify_all()
        self._player.skip()

    def pause(self) -> None:
        with self._cond:
            self.paused = True
        self._player.pause()

    def resume(self) -> None:
        with self._cond:
            self.paused = False
            self._cond.notify_all()
        self._player.resume()

    def change(self, tts: dict[str, Any]) -> None:
        """声と速さを変える。次に合成する文から効く。"""
        with self._cond:
            before = self._voice()
            self._cfg.update(tts)
            if self._voice() != before:
                self._style_id = None
            self._pacer.set_speeds(self._cfg["base_speed"], self._cfg["max_speed"])

    def skip_current(self) -> None:
        self._player.skip()

    def _skip(self, u: Utterance) -> None:
        u.mode = "skipped"
        self._notify("skipped", u)

    # ---- 合成のスレッド

    def _voice(self) -> tuple[str, str]:
        return self._cfg["speaker_name"], self._cfg["style_name"]

    def _style(self) -> int:
        with self._cond:
            style_id, voice = self._style_id, self._voice()
        if style_id is None:
            style_id = pick_style(self._tts.styles(), *voice).style_id
            with self._cond:
                if self._voice() == voice:  # 調べている間に、また変えられていなければ覚える
                    self._style_id = style_id
        return style_id

    def _next(self) -> Utterance | None:
        """次に合成する文を選び、速さを決める。None なら全部終わった。"""
        with self._cond:
            while True:
                self._cond.wait_for(lambda: (self._closed and not self._waiting) or (
                    self._waiting and len(self._ready) < self._cfg["prefetch"] and not self.paused))
                if not self._waiting:
                    return None
                u = self._waiting[0]
                lag = (self._clock.now_ms() - u.src_end_ms) / 1000 + self._ahead_sec()
                if self._pacer.should_skip(lag):
                    self._waiting.popleft()
                    u.level = self._pacer.level
                    self._skip(u)
                    continue
                self.speed = self._pacer.update(self.backlog_sec(), lag)
                u.speed, u.level = self.speed, self._pacer.level
                self._making = self._waiting.popleft()
                return u

    def run_synthesis(self) -> None:
        try:
            while (u := self._next()) is not None:
                sound = self._synthesize(u)
                with self._cond:
                    self._making = None
                    if sound is None:
                        u.mode = "unspoken"
                        self._notify("unspoken", u)
                    elif self._stopped:
                        self._skip(u)
                    else:
                        self._ready.append((u, sound))
                    self._cond.notify_all()
        finally:
            with self._cond:
                self._made_all = True
                self._cond.notify_all()

    def _synthesize(self, u: Utterance) -> TtsResult | None:
        if not self._gate.is_open():
            return None
        u.tts_start_ms = self._clock.now_ms()
        try:
            sound = self._tts.synthesize(u.ja_text, self._style(), u.speed)
        except EngineUnavailable as e:
            self._style_id = None  # 起動し直すと id が変わることがある
            self._gate.failed(str(e))
            return None
        except EngineError as e:
            self._on_error(str(e))
            return None
        self._gate.worked()
        sound = trim_silence(sound, self._cfg["trim_below_dbfs"], self._cfg["trim_keep_ms"])
        u.tts_end_ms, u.audio_sec = self._clock.now_ms(), sound.audio_sec
        return sound

    # ---- 再生のスレッド

    def run_playback(self) -> None:
        while True:
            with self._cond:
                self._cond.wait_for(lambda: self._ready or self._made_all)
                if not self._ready:
                    return
                u, sound = self._ready.popleft()
                self._cond.notify_all()  # 先読みの場所が空いた

            def started(ms: float, u: Utterance = u, sound: TtsResult = sound) -> None:
                u.play_start_ms = ms
                self._notify("start", u)
                self._record(u, sound)

            try:
                played = self._player.play(sound, started)
            except EngineError as e:
                self._on_error(str(e))
                if u.play_start_ms is None:
                    u.mode = "unspoken"
                    self._notify("unspoken", u)
                else:
                    self._notify("end", u)  # 途中まで読んだ。下げた元の音を戻せるように、終わりは必ず知らせる
                continue
            if played is None:
                self._skip(u)
                continue
            u.play_end_ms = played.end_ms
            self._notify("end", u)
            self._clock.sleep(self._cfg["gap_ms"] / 1000)
