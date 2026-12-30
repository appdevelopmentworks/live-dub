"""Mac 用の文字起こし。本物の mlx-whisper を、その場で作った小さな乱数のモデルで動かす（通信しない。出てくる文に意味はない）。"""

import json
import socket

import numpy as np
import pytest

from livedub.engines.base import EngineError

pytest.importorskip("mlx_whisper", reason="mlx-whisper は Mac だけに入れる", exc_type=ImportError)

SEC = 16000


@pytest.fixture(scope="module")
def tiny(tmp_path_factory):
    import mlx.core as mx
    from mlx.utils import tree_flatten
    from mlx_whisper.whisper import ModelDimensions, Whisper

    size = dict(n_mels=80, n_audio_ctx=1500, n_audio_state=32, n_audio_head=2, n_audio_layer=1,
                n_vocab=51865, n_text_ctx=448, n_text_state=32, n_text_head=2, n_text_layer=2)
    mx.random.seed(0)
    weights = tree_flatten(Whisper(ModelDimensions(**size), mx.float16).parameters())
    folder = tmp_path_factory.mktemp("tiny")
    mx.save_safetensors(str(folder / "weights.safetensors"),
                        {k: v.astype(mx.float16) if mx.issubdtype(v.dtype, mx.floating) else v for k, v in weights})
    (folder / "config.json").write_text(json.dumps(size))
    return folder


@pytest.fixture
def asr(config, tiny, monkeypatch):
    from livedub.engines.asr_mlx_whisper import MlxWhisperAsr

    def no_network(*args, **kwargs):
        raise AssertionError("外につなごうとした")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    engine = MlxWhisperAsr({**config["asr"], "model": str(tiny)})
    engine.load()
    yield engine
    engine.close()


def noise(sec):
    return np.random.default_rng(0).normal(0, 0.1, round(sec * SEC)).astype(np.float32)


def test_each_window_is_heard_only_once(asr, monkeypatch):
    """語の時刻を取っても、最後の語のあとの余りを文字起こしし直さない。30 秒を超えたら窓ごとに聞く。"""
    heard, decode = [], asr._decode
    monkeypatch.setattr(asr, "_decode", lambda *a: heard.append(1) or decode(*a))
    r = asr.transcribe(noise(2))
    assert len(heard) == 1 and r.text and r.words
    assert all(0 <= w.start <= w.end <= 30 for w in r.words)
    assert r.avg_logprob < 0 and 0 <= r.no_speech_prob <= 1
    r = asr.transcribe(noise(31))
    assert len(heard) == 3 and r.words[-1].start >= 30


def test_prompt_reaches_the_model(asr):
    assert asr.transcribe(noise(2), "Claude, Anthropic").avg_logprob != asr.transcribe(noise(2)).avg_logprob


def test_empty_audio_and_unloaded_model(asr):
    assert asr.transcribe(np.zeros(0, np.float32)).text == ""
    asr.close()
    with pytest.raises(EngineError, match="まだ読み込まれていません"):
        asr.transcribe(noise(1))


def test_missing_model_is_reported_without_downloading(config, tmp_path, monkeypatch):
    from livedub.engines.asr_mlx_whisper import MlxWhisperAsr

    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_CACHE", str(tmp_path))
    with pytest.raises(EngineError, match="この Mac にありません"):
        MlxWhisperAsr({**config["asr"], "model": "large-v3-turbo"}).load()
