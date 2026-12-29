import json
from types import SimpleNamespace

import httpx
import numpy as np
import pytest

from livedub.engines.base import EngineError, EngineUnavailable, TtsStyle, pick_style
from livedub.engines.asr_faster_whisper import FasterWhisperAsr, join_words
from livedub.engines.fake import FakeAsr, FakeLlm, FakeTts, silent_wav
from livedub.engines.llm_ollama import OllamaLlm, choose_think
from livedub.engines.tts_voicevox_compat import VoicevoxCompatTts, wav_seconds

GLIMMER = ["low", "medium", "high", "xhigh"]


@pytest.mark.parametrize("setting,values,expected", [
    ("auto", GLIMMER, "low"),
    ("auto", [False, "high"], False),
    ("auto", ["false"], False),
    ("auto", ["high"], None),
    ("auto", [], None),
    ("low", [], "low"),
    ("high", GLIMMER, "high"),
    ("false", GLIMMER, False),
    ("none", GLIMMER, None),
])
def test_choose_think(setting, values, expected):
    assert choose_think(setting, values) is expected or choose_think(setting, values) == expected


def ollama(config, think, lines=None, status=200, seen=None):
    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        if seen is not None:
            seen.append(json.loads(request.content))
        return httpx.Response(status, text="\n".join(json.dumps(x) for x in lines or []))
    return OllamaLlm(config["llm"], think, httpx.MockTransport(handler))


def test_ollama_separates_thinking_from_translation(config):
    seen = []
    llm = ollama(config, "low", [
        {"message": {"thinking": "We need"}},
        {"message": {"content": "こんにちは"}},
        {"message": {"content": "。"}},
        {"message": {"content": ""}, "done": True, "done_reason": "stop", "eval_count": 10, "eval_duration": 100_000_000},
    ], seen=seen)
    r = llm.generate([{"role": "user", "content": "Hello."}])
    assert (r.text, r.thinking_chars, r.output_tokens, r.truncated) == ("こんにちは。", 7, 10, False)
    assert r.tokens_per_sec == pytest.approx(100)
    assert r.first_token_sec <= r.first_text_sec <= r.total_sec
    assert seen[0]["think"] == "low"
    assert seen[0]["options"] == {"temperature": 0.2, "num_ctx": 8192, "num_predict": config["llm"]["num_predict"]}


def test_ollama_reports_truncation_and_omits_think_when_none(config):
    seen = []
    r = ollama(config, None, [{"message": {"thinking": "..."}}, {"done_reason": "length"}], seen=seen).generate([])
    assert r.truncated and r.text == "" and r.first_text_sec is None
    assert "think" not in seen[0]


def test_ollama_asks_the_model_for_think_once_when_auto(config):
    paths, sent = [], []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"thinking": {"values": GLIMMER}})
        sent.append(json.loads(request.content)["think"])
        return httpx.Response(200, text="{}")
    llm = OllamaLlm(config["llm"], transport=httpx.MockTransport(handler))
    llm.generate([])
    llm.generate([])
    assert paths == ["/api/tags", "/api/show", "/api/chat", "/api/chat"] and sent == ["low", "low"]


def test_warm_up_really_generates_and_waits_long_enough(config):
    """載せるだけだと、最初の1回が遅いときに本番の訳が時間切れになる（docs/measurements.md）。"""
    sent = []

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        sent.append((json.loads(request.content), request.extensions["timeout"]["read"]))
        return httpx.Response(200, json={})
    OllamaLlm(config["llm"], "low", httpx.MockTransport(handler)).warm_up(180)
    (body, timeout), = sent
    assert timeout == 180 and body["messages"] and body["think"] == "low"
    assert body["options"]["num_predict"] == 1 and body["options"]["num_ctx"] == config["llm"]["num_ctx"]


def test_ollama_sends_false_explicitly(config):
    seen = []
    ollama(config, False, [{}], seen=seen).generate([])
    assert seen[0]["think"] is False


@pytest.mark.parametrize("kw", [{"status": 500}, {"lines": [{"error": "out of memory"}]}])
def test_ollama_errors_become_engine_errors(config, kw):
    with pytest.raises(EngineError, match="エラー"):
        ollama(config, "low", **kw).generate([])


def test_ollama_not_running(config):
    def refuse(request):
        raise httpx.ConnectError("refused")
    with pytest.raises(EngineUnavailable, match="起動"):
        OllamaLlm(config["llm"], "low", httpx.MockTransport(refuse)).generate([])


STYLES = [TtsStyle("まお", "ノーマル", 11), TtsStyle("まお", "あまあま", 12), TtsStyle("まい", "ノーマル", 21)]


def test_pick_style():
    assert pick_style(STYLES, "", "").style_id == 11
    assert pick_style(STYLES, "まお", "あまあま").style_id == 12
    assert pick_style(STYLES, "まい", "").style_id == 21
    with pytest.raises(EngineError, match="いない人"):
        pick_style(STYLES, "いない人", "")
    with pytest.raises(EngineError, match="1つも"):
        pick_style([], "", "")


def voicevox(tts, seen):
    def handler(request):
        if request.url.path == "/audio_query":
            assert request.url.params["text"] == "テスト"
            return httpx.Response(200, json={"speedScale": 1.0, "prePhonemeLength": 0.1, "postPhonemeLength": 0.1,
                                             "accent_phrases": []})
        seen.append(json.loads(request.content))
        return httpx.Response(200, content=silent_wav(1.5))
    return VoicevoxCompatTts(tts, httpx.MockTransport(handler))


def test_tts_overrides_query(config):
    seen = []
    r = voicevox(config["tts"], seen).synthesize("テスト", 11, 1.25)
    assert r.audio_sec == pytest.approx(1.5)
    assert seen[0]["speedScale"] == 1.25 and seen[0]["prePhonemeLength"] == 0.05 and seen[0]["accent_phrases"] == []


def test_tts_none_keeps_engine_default(config):
    seen = []
    voicevox({**config["tts"], "pre_phoneme_length": None}, seen).synthesize("テスト", 11, 1.0)
    assert seen[0]["prePhonemeLength"] == 0.1


def test_fakes_return_fixed_results():
    asr = FakeAsr(texts=["a", "b"])
    assert [asr.transcribe(np.zeros(16000, np.float32)).text for _ in range(3)] == ["a", "b", "a"]
    assert FakeLlm(text="訳").generate([]).text == "訳"
    r = FakeTts(chars_per_sec=6).synthesize("あ" * 12, 1, 2.0)
    assert r.audio_sec == pytest.approx(1.0) and wav_seconds(r.wav) == pytest.approx(1.0)


def test_word_pieces_without_a_space_are_joined():
    words = join_words([(" costs", 0, 1), (" $60", 1, 2), (",000", 2, 3), (" ", 3, 3), (" now.", 3, 4)])
    assert [(w.text, w.start, w.end) for w in words] == [("costs", 0, 1), ("$60,000", 1, 3), ("now.", 3, 4)]


def test_whisper_ignores_what_it_makes_up_after_the_last_word(config):
    """1つの窓から2つ目以降が返っても使わない（余りから作られた「Thank you.」など）。"""
    def part(text):
        return SimpleNamespace(text=text, avg_logprob=-0.2, no_speech_prob=0.1,
                               words=[SimpleNamespace(word=text, start=1.0, end=2.0)])

    asr = FasterWhisperAsr(config["asr"])
    asr._model = SimpleNamespace(transcribe=lambda audio, **k: (iter([part(" Hello."), part(" Thank you.")]), None))
    assert asr.transcribe(np.zeros(5 * 16000, np.float32)).text == "Hello."
    long = asr.transcribe(np.zeros(40 * 16000, np.float32))  # 30 秒を超えたら窓ごとに
    assert long.text == "Hello. Hello." and [w.start for w in long.words] == [1.0, 31.0]
