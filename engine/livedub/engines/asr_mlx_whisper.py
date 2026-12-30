"""mlx-whisper による文字起こし（Apple シリコンの Mac の GPU で動く）。

mlx_whisper.transcribe は使わない。語の時刻を取ると、最後の語のあとの余りをもう一度文字起こしするため
（言っていない「Thank you.」などを作り、時間もかかる）。1つの窓を1回だけ聞く。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .asr_faster_whisper import SAMPLE_RATE, WINDOW, join_words
from .base import AsrResult, EngineError

WARM_UP_TEXT = " Hello, everyone."


class MlxWhisperAsr:
    """beam_size は使わない（mlx-whisper 0.4.3 にない）。確信が低いときに温度を上げて聞き直すこともしない。

    要確認: 聞き直さないことで、精度がどれだけ変わるか（docs/engines.md A5）。
    """

    def __init__(self, asr: dict[str, Any]):
        self._cfg = asr
        self._model: Any = None
        self._tokenizer: Any = None

    def load(self) -> None:
        """モデルを読み込み、語の時刻を取るところまで一度回して温める。ダウンロードはしない。"""
        if self._model is not None:
            return
        try:
            import mlx.core as mx
            from mlx_whisper.load_models import load_model
            from mlx_whisper.tokenizer import get_tokenizer
        except ImportError as e:
            raise EngineError("mlx-whisper を読み込めません（Apple シリコンの Mac と、macOS 15 以降が要ります）") from e
        from ..models import folder

        name = self._cfg["model"]
        # 名前のまま渡すと、手元にないとき勝手にダウンロードするので、必ずフォルダーを渡す
        path = Path(name) if Path(name).is_dir() else folder(name, "mlx_whisper")
        if path is None:
            raise EngineError(f"mlx-whisper のモデル {name} がこの Mac にありません（「設定」でダウンロードできます）")
        try:
            model = load_model(str(path), mx.float16)
        except (OSError, RuntimeError, ValueError, TypeError) as e:
            raise EngineError(f"mlx-whisper を読み込めません: {e}") from e
        self._tokenizer = get_tokenizer(model.is_multilingual, num_languages=model.num_languages,
                                        language=self._cfg["language"], task="transcribe")
        self._model = model
        silence = np.zeros(SAMPLE_RATE, dtype=np.float32)
        self.transcribe(silence)
        # 無音では語が出ず、語の時刻の計算が通らない。初めの1回は準備に数秒かかるので、ここで済ませる
        self._words(self._mel(silence), len(silence), self._tokenizer.encode(WARM_UP_TEXT))

    def transcribe(self, audio: np.ndarray, prompt: str | None = None, fast: bool = False) -> AsrResult:
        if self._model is None:
            raise EngineError("mlx-whisper がまだ読み込まれていません")
        texts, words, logprobs, no_speech = [], [], [], []
        try:
            for start in range(0, len(audio), WINDOW):
                part, offset = audio[start:start + WINDOW], start / SAMPLE_RATE
                mel = self._mel(part)
                r = self._decode(mel, prompt)
                texts.append(r.text.strip())
                logprobs.append(float(r.avg_logprob))
                no_speech.append(float(r.no_speech_prob))
                words += [(w["word"], offset + w["start"], offset + w["end"]) for w in self._words(mel, len(part), r.tokens)]
        except (RuntimeError, ValueError) as e:
            raise EngineError(f"文字起こしに失敗しました: {e}") from e
        if not texts:
            return AsrResult("", 0.0, 1.0)
        # 捨てる判定に使うので、複数あるときは悪いほうを採る
        return AsrResult(" ".join(t for t in texts if t), min(logprobs), max(no_speech), join_words(words))

    def _mel(self, audio: np.ndarray) -> Any:
        import mlx.core as mx
        from mlx_whisper.audio import N_FRAMES, N_SAMPLES, log_mel_spectrogram, pad_or_trim

        mel = log_mel_spectrogram(audio, n_mels=self._model.dims.n_mels, padding=N_SAMPLES)
        return pad_or_trim(mel, N_FRAMES, axis=-2).astype(mx.float16)

    def _decode(self, mel: Any, prompt: str | None) -> Any:
        from mlx_whisper.decoding import DecodingOptions

        # 前の空白は、Whisper が語の頭とみなす形
        tokens = self._tokenizer.encode(" " + prompt.strip()) if prompt else None
        return self._model.decode(mel, DecodingOptions(language=self._cfg["language"], without_timestamps=True, prompt=tokens))

    def _words(self, mel: Any, samples: int, tokens: list[int]) -> list[dict[str, Any]]:
        from mlx_whisper.audio import HOP_LENGTH
        from mlx_whisper.timing import add_word_timestamps

        segment = {"seek": 0, "start": 0.0, "end": samples / SAMPLE_RATE, "tokens": tokens}
        add_word_timestamps(segments=[segment], model=self._model, tokenizer=self._tokenizer, mel=mel,
                            num_frames=samples // HOP_LENGTH, last_speech_timestamp=0.0)
        return segment["words"]

    def close(self) -> None:
        if self._model is not None:
            import mlx.core as mx

            self._model = self._tokenizer = None
            mx.clear_cache()
