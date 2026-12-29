"""faster-whisper による文字起こし。"""

from __future__ import annotations

from typing import Any

import numpy as np

from ..cuda_libs import CudaLibraryError, preload_cublas
from .base import AsrResult, EngineError

SAMPLE_RATE = 16000


class FasterWhisperAsr:
    def __init__(self, asr: dict[str, Any]):
        self._cfg = asr
        self._model = None

    def load(self) -> None:
        """モデルを読み込み、無音で一度回して温める。ダウンロードはしない。読み込み済みなら何もしない。"""
        if self._model is not None:
            return
        if self._cfg["device"] == "cuda":
            try:
                preload_cublas()
            except CudaLibraryError as e:
                raise EngineError(str(e)) from e
        from faster_whisper import WhisperModel
        from huggingface_hub.errors import LocalEntryNotFoundError

        name = self._cfg["model"]
        try:
            self._model = WhisperModel(name, device=self._cfg["device"],
                                       compute_type=self._cfg["compute_type"], local_files_only=True)
        except LocalEntryNotFoundError as e:
            raise EngineError(f"faster-whisper のモデル {name} がこの PC にありません") from e
        except (RuntimeError, ValueError) as e:
            raise EngineError(f"faster-whisper を読み込めません: {e}") from e
        self.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32))

    def transcribe(self, audio: np.ndarray, prompt: str | None = None, fast: bool = False) -> AsrResult:
        if self._model is None:
            raise EngineError("faster-whisper がまだ読み込まれていません")
        try:
            segments, _ = self._model.transcribe(
                audio,
                language=self._cfg["language"],
                beam_size=1 if fast else self._cfg["beam_size"],
                vad_filter=False,  # 区切りは segmenter で済ませる
                condition_on_previous_text=self._cfg["condition_on_previous_text"],
                initial_prompt=prompt,
                without_timestamps=True,
            )
            parts = list(segments)  # ここで実際に計算が走る
        except RuntimeError as e:
            raise EngineError(f"文字起こしに失敗しました: {e}") from e
        if not parts:
            return AsrResult("", 0.0, 1.0)
        return AsrResult(
            " ".join(p.text.strip() for p in parts),
            # 捨てる判定に使うので、複数あるときは悪いほうを採る
            min(p.avg_logprob for p in parts),
            max(p.no_speech_prob for p in parts),
        )

    def close(self) -> None:
        if self._model is not None:
            self._model.model.unload_model()
            self._model = None
