import io
import wave

import numpy as np
import pytest

from livedub.engines.base import TtsResult
from livedub.engines.fake import silent_wav
from livedub.pipeline.trim import trim_silence


def sound(*parts, channels=1, rate=1000):
    a = np.concatenate([np.full(round(sec * rate), v, "<i2") for v, sec in parts])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.repeat(a, channels).tobytes())
    return TtsResult(buf.getvalue(), len(a) / rate)


@pytest.mark.parametrize("channels", [1, 2])
def test_silence_around_the_voice_is_cut(channels):
    out = trim_silence(sound((50, 0.2), (9000, 0.5), (0, 0.4), (-9000, 0.5), (50, 0.3), channels=channels), -40, 30)
    assert out.audio_sec == pytest.approx(0.5 + 0.4 + 0.5 + 0.06)  # 途中の間は残す
    with wave.open(io.BytesIO(out.wav)) as w:
        assert w.getnframes() == 1460 and w.getnchannels() == channels


def test_short_margin_and_silence_are_left_alone():
    assert trim_silence(sound((9000, 0.5)), -40, 30).audio_sec == 0.5
    silent = TtsResult(silent_wav(1), 1.0)
    assert trim_silence(silent, -40, 30) is silent
