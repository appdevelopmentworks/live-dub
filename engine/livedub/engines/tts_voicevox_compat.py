"""VOICEVOX 互換の API による読み上げ（AivisSpeech、VOICEVOX）。"""

from __future__ import annotations

import io
import wave
from typing import Any

import httpx

from .base import EngineError, TtsResult, TtsStyle

NOT_RUNNING = "AivisSpeech につながりません。AivisSpeech を起動してください"


def wav_seconds(wav: bytes) -> float:
    with wave.open(io.BytesIO(wav)) as w:
        return w.getnframes() / w.getframerate()


def pick_style(styles: list[TtsStyle], speaker: str, style: str) -> TtsStyle:
    """名前から話者を選ぶ（id は固定ではない）。どちらも空なら一覧の先頭。"""
    for s in styles:
        if speaker in ("", s.speaker_name) and style in ("", s.style_name):
            return s
    raise EngineError(f"話者「{speaker}」のスタイル「{style}」が見つかりません" if styles
                      else "AivisSpeech に話者が1つも入っていません")


class VoicevoxCompatTts:
    def __init__(self, tts: dict[str, Any], transport: httpx.BaseTransport | None = None):
        self._client = httpx.Client(base_url=tts["base_url"], transport=transport, trust_env=False,
                                    timeout=tts["timeout_sec"])
        # None の項目は上書きせず、エンジンの既定値のまま使う
        self._overrides = {k: v for k, v in {
            "prePhonemeLength": tts["pre_phoneme_length"],
            "postPhonemeLength": tts["post_phoneme_length"],
            "intonationScale": tts["intonation_scale"],
            "tempoDynamicsScale": tts["tempo_dynamics_scale"],
        }.items() if v is not None}

    def _request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        try:
            r = self._client.request(method, path, **kw)
            r.raise_for_status()
            return r
        except httpx.HTTPStatusError as e:
            raise EngineError(f"AivisSpeech がエラーを返しました（{e.response.status_code}）: {e.response.text[:200]}") from e
        except httpx.TimeoutException as e:
            raise EngineError("AivisSpeech の応答が時間内に返りませんでした") from e
        except httpx.TransportError as e:
            raise EngineError(NOT_RUNNING) from e

    def version(self) -> str:
        return self._request("GET", "/version").json()

    def styles(self) -> list[TtsStyle]:
        return [TtsStyle(sp["name"], st["name"], st["id"])
                for sp in self._request("GET", "/speakers").json() for st in sp["styles"]]

    def synthesize(self, text: str, style_id: int, speed: float) -> TtsResult:
        query = self._request("POST", "/audio_query", params={"speaker": style_id, "text": text}).json()
        query |= self._overrides | {"speedScale": speed}
        wav = self._request("POST", "/synthesis", params={"speaker": style_id}, json=query).content
        return TtsResult(wav, wav_seconds(wav))

    def close(self) -> None:
        self._client.close()
