"""合成した音の前後の無音を切る（docs/pipeline.md §8）。文の間は gap_ms だけで決める。"""

from __future__ import annotations

import io
import wave

import numpy as np

from ..engines.base import TtsResult


def trim_silence(sound: TtsResult, below_dbfs: float, keep_ms: float) -> TtsResult:
    """below_dbfs より小さい音だけの部分を前後から切り、keep_ms だけ残す。声が見つからないときや 16bit 以外は、そのまま返す。"""
    with wave.open(io.BytesIO(sound.wav)) as w:
        params, raw = w.getparams(), w.readframes(w.getnframes())
    if params.sampwidth != 2:
        return sound
    frames = np.frombuffer(raw, "<i2").reshape(-1, params.nchannels)
    loud = np.flatnonzero(np.abs(frames.astype(np.int32)).max(axis=1) > 32768 * 10 ** (below_dbfs / 20))
    if not len(loud):
        return sound
    keep = round(keep_ms / 1000 * params.framerate)
    body = frames[max(0, loud[0] - keep):loud[-1] + 1 + keep]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams(params)
        w.writeframes(body.tobytes())
    return TtsResult(buf.getvalue(), len(body) / params.framerate)
