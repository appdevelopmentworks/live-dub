import sys
import threading
import time

import numpy as np
import pytest

from livedub.clock import Clock
from livedub.engines.base import EngineError, TtsResult
from livedub.engines.fake import silent_wav
from livedub.playback import MutePlayer, SoundPlayer, decode_wav, output_devices
from livedub.sources.file import FileSource, read_audio


def test_file_source_runs_in_real_time():
    clock, audio = Clock(20), np.arange(16000 * 2 + 5, dtype=np.float32)
    chunks = [(clock.now_ms(), c) for c in FileSource(audio, "x", 20).frames(clock)]
    assert np.array_equal(np.concatenate([c for _, c in chunks]), audio)
    for i, (t, _) in enumerate(chunks[:-1]):
        assert t >= (i + 1) * 20 - 1
    assert chunks[-1][0] < 2600


def test_file_source_stops():
    source, clock = FileSource(np.zeros(16000 * 60, np.float32), "x", 20), Clock()
    threading.Timer(0.1, source.stop).start()
    start = time.perf_counter()
    list(source.frames(clock))
    assert time.perf_counter() - start < 1


def test_reads_wav_and_rejects_other_files(tmp_path):
    good, bad = tmp_path / "a.wav", tmp_path / "b.wav"
    good.write_bytes(silent_wav(1.0, 44100))
    bad.write_text("これは音声ではない", encoding="utf-8")
    audio = read_audio(good)
    assert audio.dtype == np.float32 and len(audio) == pytest.approx(16000, abs=50)
    with pytest.raises(EngineError):
        read_audio(bad)


def test_mute_player_takes_the_length_of_the_sound():
    clock = Clock(5)  # 速く回すほど、OS の待ち時間のぶれが大きく見える
    starts = []
    p = MutePlayer(clock).play(TtsResult(b"", 2.0), starts.append)
    assert starts == [p.start_ms] and p.end_ms - p.start_ms == pytest.approx(2000, abs=300)


def test_mute_player_pause_and_skip():
    clock = Clock(20)
    player = MutePlayer(clock)
    threading.Timer(clock.real(1), player.pause).start()
    threading.Timer(clock.real(4), player.resume).start()
    p = player.play(TtsResult(b"", 2.0), lambda ms: None)
    assert p.end_ms - p.start_ms == pytest.approx(5000, abs=600)
    threading.Timer(clock.real(1), player.skip).start()
    p = player.play(TtsResult(b"", 60.0), lambda ms: None)
    assert p.end_ms - p.start_ms < 3000 and player.remaining_sec() == 0


def test_decode_wav():
    data, rate = decode_wav(silent_wav(0.5, 24000))
    assert data.shape == (12000, 1) and rate == 24000


@pytest.mark.skipif(sys.platform != "win32", reason="Windows の音の出力を使う")
def test_sound_player_works_from_another_thread():
    """パイプラインは再生専用のスレッドで鳴らす。無音なので何も聞こえない。"""
    clock, played, starts = Clock(), [], []
    try:
        player = SoundPlayer(clock)
    except EngineError as e:
        pytest.skip(str(e))
    sound = TtsResult(silent_wav(0.4, 44100), 0.4)

    def work():
        played.extend(player.play(sound, starts.append) for _ in range(2))
    t = threading.Thread(target=work)
    t.start()
    t.join(10)
    player.close()
    assert len(played) == 2 and starts == [p.start_ms for p in played]
    for p in played:
        assert p.end_ms - p.start_ms == pytest.approx(400, abs=60)


class FakeSound:
    """sounddevice の代わり。名前の一部が同じ出力先が並んでいる。"""

    devices = [{"name": n, "max_output_channels": c} for n, c in
               (("2- USB Audio", 2), ("USB Audio", 2), ("マイク", 0), ("MME の USB Audio", 2))]

    def query_hostapis(self):
        return [{"name": "MME", "devices": [3], "default_output_device": 3},
                {"name": "Windows WASAPI", "devices": [0, 1, 2], "default_output_device": 0}]

    def query_devices(self, i):
        return self.devices[i]

    def WasapiSettings(self, **kw):
        return kw


@pytest.mark.skipif(sys.platform != "win32", reason="WASAPI の一覧を使う")
def test_output_device_with_the_exact_name_comes_first(monkeypatch):
    monkeypatch.setitem(sys.modules, "sounddevice", FakeSound())
    assert output_devices() == ["2- USB Audio", "USB Audio"]
    assert SoundPlayer(Clock(), "USB Audio")._device == 1
    assert SoundPlayer(Clock(), "2- USB")._device == 0  # 一部だけでもよい
    with pytest.raises(EngineError, match="見つかりません"):
        SoundPlayer(Clock(), "外した機器")
