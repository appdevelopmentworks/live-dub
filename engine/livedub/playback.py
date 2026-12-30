"""読み上げた音の再生。始まりと終わりは、実際に音が出る時刻を残す。"""

from __future__ import annotations

import io
import sys
import threading
import wave
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from .clock import Clock
from .engines.base import EngineError, TtsResult


@dataclass(frozen=True)
class Played:
    start_ms: float
    end_ms: float


class Player(Protocol):
    def play(self, sound: TtsResult, on_start) -> Played | None:
        """終わるまで待つ。始まったら on_start(始まった時刻) を呼ぶ。始まる前に止められたら None。"""
        ...
    def remaining_sec(self) -> float: ...
    def pause(self) -> None: ...
    def resume(self) -> None: ...
    def skip(self) -> None:
        """いま読んでいる文をやめる。"""
        ...
    def close(self) -> None: ...


class MutePlayer:
    """音を出さず、再生にかかる時間だけ進める（測定とテスト用）。"""

    def __init__(self, clock: Clock):
        self._clock = clock
        self._cond = threading.Condition()
        self._paused = self._skip = self._closed = False
        self._left = 0.0  # 残りの秒（最後に確かめた時点）
        self._since: float | None = None  # 再生中なら、_left を確かめた時刻

    def _settle(self) -> None:
        if self._since is not None:
            now = self._clock.now_ms()
            self._left = max(0.0, self._left - (now - self._since) / 1000)
            self._since = now

    def play(self, sound: TtsResult, on_start) -> Played | None:
        with self._cond:
            self._skip = False
            self._left = sound.audio_sec
            self._cond.wait_for(lambda: not self._paused or self._skip or self._closed)
            if self._skip or self._closed:
                self._left = 0.0
                return None
            start = self._since = self._clock.now_ms()
        on_start(start)
        with self._cond:
            while not (self._skip or self._closed):
                self._settle()
                if self._left <= 0:
                    break
                self._cond.wait(None if self._paused else self._clock.real(self._left))
            self._left, self._since = 0.0, None
        return Played(start, self._clock.now_ms())

    def remaining_sec(self) -> float:
        with self._cond:
            self._settle()
            return self._left

    def pause(self) -> None:
        with self._cond:
            self._settle()
            self._paused, self._since = True, None
            self._cond.notify_all()

    def resume(self) -> None:
        with self._cond:
            if self._paused and self._left > 0:
                self._since = self._clock.now_ms()
            self._paused = False
            self._cond.notify_all()

    def skip(self) -> None:
        with self._cond:
            self._skip = True
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()


def decode_wav(wav: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(wav)) as w:
        if w.getsampwidth() != 2:
            raise EngineError("16bit ではない WAV は再生できません")
        data = np.frombuffer(w.readframes(w.getnframes()), np.int16)
        return data.reshape(-1, w.getnchannels()), w.getframerate()


_com = threading.local()


def _use_com() -> None:
    """WASAPI は、使うスレッドごとに COM の初期化が要る。ないと「Unanticipated host error」で開けない。"""
    if sys.platform == "win32" and not getattr(_com, "ready", False):
        import ctypes

        ctypes.windll.ole32.CoInitializeEx(None, 0)  # 0 = COINIT_MULTITHREADED。初期化済みなら何も起きない
        _com.ready = True


def _wasapi(sd) -> dict | None:
    return next((a for a in sd.query_hostapis() if "WASAPI" in a["name"]), None)


def _outputs(sd, api: dict) -> dict[int, str]:
    found = {i: sd.query_devices(i) for i in api["devices"]}
    return {i: d["name"] for i, d in found.items() if d["max_output_channels"] > 0}


def output_devices() -> list[str]:
    """選べる音の出力先。LiveDub を開いた後につないだ機器は、開き直すまで出ない（PortAudio が起動時に調べるため）。"""
    import sounddevice as sd

    if sys.platform != "win32":
        return [d["name"] for d in sd.query_devices() if d["max_output_channels"] > 0]
    api = _wasapi(sd)
    return list(_outputs(sd, api).values()) if api else []


class SoundPlayer:
    """sounddevice で鳴らす。出力は開いたままにし、文の頭が遅れたり切れたりしないようにする。"""

    def __init__(self, clock: Clock, device: str = ""):
        import sounddevice as sd

        self._sd, self._clock = sd, clock
        self._device, self._extra = self._choose(device)
        self._stream = None
        self._format: tuple[int, int] | None = None
        self._lock = threading.Lock()
        self._data = np.zeros((0, 1), np.int16)
        self._pos = 0
        self._paused = self._closed = False
        self._start_ms: float | None = None
        self._end_ms = 0.0
        self._started, self._finished = threading.Event(), threading.Event()

    def _choose(self, name: str):
        """Windows では遅れの小さい WASAPI を使う（既定の MME は 0.1 秒以上遅れる）。"""
        sd = self._sd
        if sys.platform != "win32":
            return name or None, None
        api = _wasapi(sd)
        if api is None:
            return name or None, None
        device = api["default_output_device"]
        if name:
            outputs = _outputs(sd, api)
            found = [i for i, n in outputs.items() if n == name] or [i for i, n in outputs.items() if name in n]
            if not found:
                raise EngineError(f"音の出力先「{name}」が見つかりません。「設定」で選び直してください")
            device = found[0]
        if device < 0:
            raise EngineError("音の出力先がありません")
        return device, sd.WasapiSettings(auto_convert=True)

    def _open(self, rate: int, channels: int) -> None:
        if self._format == (rate, channels) and self._stream.active:
            return
        _use_com()
        if self._stream:
            self._stream.close()
        try:
            self._stream = self._sd.OutputStream(samplerate=rate, channels=channels, dtype="int16", latency="low",
                                                 device=self._device, extra_settings=self._extra,
                                                 callback=self._callback)
            self._stream.start()
        except self._sd.PortAudioError as e:
            self._stream, self._format = None, None
            raise EngineError(f"音の出力先を開けません: {e}") from e
        self._format = (rate, channels)

    def _callback(self, out, frames, times, status) -> None:
        out.fill(0)
        with self._lock:
            left = len(self._data) - self._pos
            if self._paused or left <= 0:
                return
            n = min(frames, left)
            out[:n] = self._data[self._pos:self._pos + n]
            self._pos += n
            # この音が実際に出るのは少し先。機器が時刻を返さないときは、出力の遅れの見積もりを使う
            delay = times.outputBufferDacTime - times.currentTime
            if not 0 < delay < 1:
                delay = self._stream.latency
            now = self._clock.now_ms()
            if self._start_ms is None:
                self._start_ms = now + delay * 1000
                self._started.set()
            if n == left:
                self._end_ms = now + (delay + n / self._format[0]) * 1000
                self._finished.set()

    def play(self, sound: TtsResult, on_start) -> Played | None:
        data, rate = decode_wav(sound.wav)
        self._open(rate, data.shape[1])
        with self._lock:
            if self._closed:
                return None
            self._started.clear()
            self._finished.clear()
            self._data, self._pos, self._start_ms = data, 0, None
        if not len(data):
            return None
        self._started.wait()
        start = self._start_ms
        if start is None:
            return None  # 始まる前に止められた
        on_start(start)
        while not self._finished.wait(1.0):
            if not self._stream.active:  # 出力先が外れた
                with self._lock:
                    self._data = self._data[:0]
                raise EngineError("音の出力先が使えなくなりました")
        self._clock.sleep((self._end_ms - self._clock.now_ms()) / 1000)
        return Played(start, self._end_ms)

    def remaining_sec(self) -> float:
        with self._lock:
            return max(0, len(self._data) - self._pos) / self._format[0] if self._format else 0.0

    def pause(self) -> None:
        with self._lock:
            self._paused = True

    def resume(self) -> None:
        with self._lock:
            self._paused = False

    def skip(self) -> None:
        with self._lock:
            self._data, self._pos = self._data[:0], 0
            self._end_ms = self._clock.now_ms()
            self._started.set()
            self._finished.set()

    def close(self) -> None:
        with self._lock:
            self._closed = True
        self.skip()
        if self._stream:
            _use_com()
            self._stream.close()
