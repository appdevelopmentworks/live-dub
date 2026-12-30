"""1セッション分のパイプライン。段ごとに専用のスレッドを1本ずつ持ち、順番を入れ替えない。

  聞く（声の検出・区切り）→ 文字起こし → 文に組み直す → 翻訳 → 合成 → 再生
"""

from __future__ import annotations

import logging
import queue
import statistics
import threading
from collections import deque
from collections.abc import Callable, Iterator
from typing import Any, Protocol

import numpy as np

from ..clock import Clock
from ..config import Config
from ..engines import Engines
from ..engines.base import AsrResult, EngineError, EngineUnavailable, TtsResult
from ..playback import Player
from ..recording import VoiceRecorder, session_dir
from ..store import SegmentRow, Store, Utterance
from .hallucination import drop_reason, rms_dbfs
from .lag import lag_sec, sections_sec
from .pacing import SUMMARY, Pacer
from .partial import AsrInbox, Partial, PartialTimer
from .segmenter import FRAME_SAMPLES, SAMPLE_RATE, Segment, Segmenter
from .sentence import Sentence, SentenceBuilder, Source, Token, find_cut, prompt_tail
from .speak import Gate, Speaker
from .translate import budget_chars, build_messages, clean_output

log = logging.getLogger(__name__)

Emit = Callable[[dict[str, Any]], None]


class AudioSource(Protocol):
    kind: str
    name: str

    def frames(self, clock: Clock) -> Iterator[np.ndarray]: ...
    def stop(self) -> None: ...


class Session:
    def __init__(self, config: Config, engines: Engines, source: AudioSource, vad: Callable[[np.ndarray], float],
                 player: Player, store: Store, clock: Clock, emit: Emit, note: str = ""):
        self._config, self._engines, self._source, self._vad = config, engines, source, vad
        self._player, self._store, self._clock, self._emit, self._note = player, store, clock, emit, note
        self.id: int | None = None
        self.error: BaseException | None = None
        self._segmenter = Segmenter(config["vad"])
        self._builder = SentenceBuilder(config["sentence"])
        self._pacer = Pacer(config["pacing"], config["tts"]["base_speed"], config["tts"]["max_speed"])
        self._inbox = AsrInbox()
        self._early_cuts: queue.Queue[tuple[float, float, str]] = queue.Queue()  # 文字起こしの段が見つけた、切ってよい所
        self._texts: queue.Queue[tuple[list[Token], SegmentRow] | None] = queue.Queue()
        self._sentences: queue.Queue[Utterance | None] = queue.Queue()
        retry = config["session"]["retry_sec"]
        self._llm_gate = Gate(clock, retry, lambda ok, msg: self._status("llm", ok, msg))
        self._speaker = Speaker(config, engines.tts, player, clock, self._pacer,
                                Gate(clock, retry, lambda ok, msg: self._status("tts", ok, msg)),
                                self._on_speak, self._on_error, self._record)
        self._recorder: VoiceRecorder | None = None
        self._recent: deque[dict[str, Any]] = deque(maxlen=config["session"]["lag_window"])
        self._asr_times: dict[int, SegmentRow] = {}
        self._glossary = config.data.get("glossary", [])

    # ---- 外からの操作

    def prepare(self) -> None:
        """モデルを載せて温める。文字起こしが使えないときだけ失敗にする（翻訳と読み上げは後からつなぎ直す）。"""
        self._engines.asr.load()
        try:
            self._engines.llm.warm_up(self._config["bench"]["load_timeout_sec"])
            self._engines.llm.generate(self._messages("Hello, everyone.", 1.0, False))
        except EngineError as e:
            self._llm_gate.failed(str(e))
        try:
            self._speaker.prepare()
        except EngineError as e:
            self._status("tts", False, str(e))

    def run(self) -> int:
        """最後まで流し、セッションの id を返す。"""
        self.id = self._store.start_session(self._source.kind, self._source.name, self._config.data, self._note)
        if self._config["voice"]["save"]:
            self._recorder = VoiceRecorder(session_dir(self._config, self.id) / "tts", self._on_error)
        self._clock.reset()
        self._emit({"type": "session", "state": "running", "id": self.id, "source": self._source.name})
        stages = [("listen", self._listen, self._inbox.close),
                  ("asr", self._transcribe, lambda: self._texts.put(None)),
                  ("sentence", self._assemble, lambda: self._sentences.put(None)),
                  ("translate", self._translate, self._speaker.finish),
                  ("synthesis", self._speaker.run_synthesis, lambda: None),
                  ("playback", self._speaker.run_playback, lambda: None)]
        threads = [threading.Thread(target=self._guard, args=s, name=s[0], daemon=True) for s in stages]
        for t in threads:
            t.start()
        try:
            for t in threads:
                t.join()
        finally:
            if self._recorder:
                self._recorder.close()
            self._store.end_session(self.id)
            self._emit({"type": "session", "state": "stopped", "id": self.id})
        if self.error:
            raise self.error
        return self.id

    def stop(self) -> None:
        """取り込みと読み上げをすぐやめる。聞き終えた分の文字起こしと訳は最後まで残す。"""
        self._source.stop()
        self._speaker.stop()

    def pause(self) -> None:
        self._speaker.pause()

    def resume(self) -> None:
        self._speaker.resume()

    def skip(self) -> None:
        self._speaker.skip_current()

    def change_tts(self, tts: dict[str, Any]) -> None:
        """声と速さを変える。"""
        self._speaker.change(tts)

    @property
    def paused(self) -> bool:
        return self._speaker.paused

    @property
    def saved_voices(self) -> int:
        """音声を保存した文の数。"""
        return self._recorder.saved if self._recorder else 0

    # ---- 共通

    def _guard(self, name: str, stage: Callable[[], None], close: Callable[[], None]) -> None:
        """段が思わぬ例外で落ちたら、全体を止めて理由を残す（黙って止まらないように）。"""
        try:
            stage()
        except Exception as e:
            log.exception("%s の段が落ちました", name)
            self.error = self.error or e
            self._on_error(f"処理が止まりました（{name}）: {e}")
            self.stop()
        finally:
            close()

    def _status(self, engine: str, ok: bool, message: str) -> None:
        self._emit({"type": "status", "engine": engine, "ok": ok, "message": message})

    def _on_error(self, message: str) -> None:
        self._emit({"type": "error", "message": message})

    # ---- 聞く

    def _listen(self) -> None:
        cfg = self._config["asr"]
        timer = PartialTimer(cfg["partial_interval_sec"])
        rest = np.zeros(0, np.float32)
        for chunk in self._source.frames(self._clock):
            rest = np.concatenate([rest, chunk])
            while len(rest) >= FRAME_SAMPLES:
                frame, rest = rest[:FRAME_SAMPLES], rest[FRAME_SAMPLES:]
                self._cut(self._segmenter.push(frame, self._vad(frame)))
            while not self._early_cuts.empty():
                self._cut(self._segmenter.cut_at(*self._early_cuts.get()))
            now = self._clock.now_ms()
            if (cfg["partial_enabled"] or cfg["early_cut"]) and timer.due(self._segmenter.speaking, now):
                if self._inbox.offer_partial(Partial(*self._segmenter.current())):
                    timer.done(now)
        self._cut(self._segmenter.flush())

    def _cut(self, segments: list[Segment]) -> None:
        for s in segments:
            row = SegmentRow(self.id, s.start_ms, s.end_ms, s.speech_end_ms, self._clock.now_ms(), s.cut_reason)
            self._inbox.put((s, row))

    # ---- 文字起こし

    def _transcribe(self) -> None:
        cfg, asr = self._config["asr"], self._engines.asr
        terms = ", ".join(g["en"] for g in self._glossary)
        said = ""  # 直前に確定した文字の終わり
        while (item := self._inbox.get()) is not None:
            kind, body = item
            if kind == "partial":
                self._look_ahead(body)
                continue
            segment, row = body
            tail = prompt_tail(said, cfg["prompt_tail_chars"], self._config["sentence"]["abbreviations"])
            row.asr_start_ms = self._clock.now_ms()
            try:
                result = asr.transcribe(segment.audio, prompt=" ".join(filter(None, [terms and f"{terms}.", tail])) or None)
            except EngineError as e:
                row.dropped, row.drop_reason = 1, "error"
                self._on_error(str(e))
            else:
                row.text, row.avg_logprob, row.no_speech_prob = result.text, result.avg_logprob, result.no_speech_prob
                row.drop_reason = drop_reason(result, rms_dbfs(segment.audio), len(segment.audio) / SAMPLE_RATE, cfg)
                row.dropped = int(row.drop_reason is not None)
            row.asr_end_ms = self._clock.now_ms()
            self._store.save(row)
            self._asr_times[row.id] = row
            if not row.dropped:
                said = f"{said} {row.text}"[-cfg["prompt_tail_chars"]:]
                self._texts.put((self._tokens(result, row), row))

    def _look_ahead(self, partial: Partial) -> None:
        """話している途中の字幕を出し、もう終わっている文があれば、そこで切ってもらう。"""
        cfg = self._config["asr"]
        try:
            result = self._engines.asr.transcribe(partial.audio, fast=True)
        except EngineError:
            return
        if self._inbox.has_segment():
            return  # その間に区切りが決まったので、もう古い
        if cfg["partial_enabled"] and result.text:
            self._emit({"type": "partial", "text": result.text})
        if cfg["early_cut"] and (cut := find_cut(result.words, cfg, self._config["sentence"]["abbreviations"])):
            target, latest, reason = cut
            self._early_cuts.put((partial.start_ms + target * 1000, partial.start_ms + latest * 1000, reason))

    @staticmethod
    def _tokens(result: AsrResult, row: SegmentRow) -> list[Token]:
        """語ごとの時刻を付ける。最後の語の終わりは、語の時刻より確かな「最後に声が聞こえた時刻」にする。"""
        words = result.words
        if not words:  # 語の時刻を返さないエンジンでは、区切り全体の時刻を使う
            whole = Source(row.id, row.audio_start_ms, row.speech_end_ms)
            return [(w, whole) for w in result.text.split()]
        out: list[Token] = []
        for i, w in enumerate(words):
            end = row.speech_end_ms if i == len(words) - 1 else min(row.speech_end_ms, row.audio_start_ms + w.end * 1000)
            out.append((w.text, Source(row.id, round(row.audio_start_ms + w.start * 1000), round(end))))
        return out

    # ---- 文に組み直す

    def _assemble(self) -> None:
        while True:
            deadline = self._builder.next_deadline_ms
            wait = None if deadline is None else self._clock.real((deadline - self._clock.now_ms()) / 1000)
            try:
                item = self._texts.get(timeout=wait)
            except queue.Empty:
                self._ready(self._builder.tick(self._clock.now_ms()))
                continue
            if item is None:
                self._ready(self._builder.flush(self._clock.now_ms()))
                return
            tokens, row = item
            self._ready(self._builder.add(tokens, row.cut_reason, self._clock.now_ms()))

    def _ready(self, sentences: list[Sentence]) -> None:
        for s in sentences:
            u = Utterance(self.id, list(s.segment_ids), s.text, s.src_start_ms, s.src_end_ms, self._clock.now_ms(),
                          mode="filler" if s.filler else "full")
            self._store.save(u)
            self._emit({"type": "source", "id": u.id, "text": u.src_text, "start_ms": round(u.src_start_ms),
                        "end_ms": round(u.src_end_ms), "filler": s.filler})
            if not s.filler:
                self._sentences.put(u)

    # ---- 翻訳

    def _messages(self, text: str, sec: float, summary: bool,
                  pairs: list[tuple[str, str]] | None = None) -> list[dict[str, str]]:
        llm = self._config["llm"]
        return build_messages(text, budget_chars(sec, self._speaker.speed, llm, summary), llm, pairs=pairs or [],
                              glossary=self._glossary, summary=summary)

    def _translate(self) -> None:
        pairs: deque[tuple[str, str]] = deque(maxlen=max(1, self._config["llm"]["context_pairs"]))
        while (u := self._sentences.get()) is not None:
            # 一時停止中のたまりは遅れではないので、要約訳にしない
            summary = self._pacer.level >= SUMMARY and not self._speaker.paused
            reason = self._translate_one(u, summary, list(pairs))
            if reason is not None:
                u.mode = "untranslated"
                self._store.save(u)
                self._emit({"type": "translation", "id": u.id, "text": "", "mode": u.mode, "message": reason})
                continue
            pairs.append((u.src_text, u.ja_text))
            self._store.save(u)
            self._emit({"type": "translation", "id": u.id, "text": u.ja_text, "mode": u.mode})
            self._speaker.enqueue(u)

    def _translate_one(self, u: Utterance, summary: bool, pairs: list[tuple[str, str]]) -> str | None:
        """訳せなかったら理由を返す。"""
        if not self._llm_gate.is_open():
            return "翻訳が止まっています"
        u.mode = "summary" if summary else "full"
        u.llm_start_ms = self._clock.now_ms()
        try:
            r = self._engines.llm.generate(self._messages(u.src_text, (u.src_end_ms - u.src_start_ms) / 1000, summary, pairs))
        except EngineUnavailable as e:
            self._llm_gate.failed(str(e))
            return str(e)
        except EngineError as e:
            return str(e)
        finally:
            u.llm_end_ms = self._clock.now_ms()
        self._llm_gate.worked()
        if r.first_token_sec is not None:
            u.llm_first_token_ms = u.llm_start_ms + r.first_token_sec * 1000
        u.ja_text = clean_output(r.text)
        return None if u.ja_text else "訳が空でした"

    # ---- 読み上げからの知らせ

    def _record(self, u: Utterance, sound: TtsResult) -> None:
        if self._recorder:
            self._recorder.add(u.id, sound.wav)

    def _on_speak(self, event: str, u: Utterance) -> None:
        self._store.save(u)
        self._emit({"type": "speaking", "event": event, "id": u.id, "speed": u.speed, "level": u.level})
        if event == "start":
            last = self._asr_times[u.segment_ids[-1]]
            row = vars(u) | {k: getattr(last, k) for k in ("cut_ms", "asr_start_ms", "asr_end_ms")}
            self._recent.append(row)
            self._emit({"type": "lag", "id": u.id, "lag_sec": round(lag_sec(row), 2),
                        "median_sec": round(statistics.median(lag_sec(r) for r in self._recent), 2),
                        "backlog_sec": round(self._speaker.backlog_sec(), 2),
                        "sections": {k: round(v, 2) for k, v in (sections_sec(row) or {}).items()}})
