"""silero-vad v6（faster-whisper に同梱の ONNX）を、流れてくる音に1枠ずつ当てる。CPU で動く。"""

from __future__ import annotations

from pathlib import Path

import numpy as np

CONTEXT_SAMPLES = 64  # 前の枠の終わりを頭に付けて渡す決まり


class SileroVad:
    def __init__(self) -> None:
        import onnxruntime
        from faster_whisper.utils import get_assets_path

        opts = onnxruntime.SessionOptions()
        opts.inter_op_num_threads = opts.intra_op_num_threads = 1
        opts.log_severity_level = 3
        self._session = onnxruntime.InferenceSession(str(Path(get_assets_path()) / "silero_vad_v6.onnx"),
                                                     providers=["CPUExecutionProvider"], sess_options=opts)
        self.reset()

    def reset(self) -> None:
        self._h = np.zeros((1, 1, 128), np.float32)
        self._c = np.zeros((1, 1, 128), np.float32)
        self._context = np.zeros(CONTEXT_SAMPLES, np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        """512 サンプル（16kHz・float32）の声の確率。"""
        x = np.concatenate([self._context, frame])[None].astype(np.float32)
        out, self._h, self._c = self._session.run(None, {"input": x, "h": self._h, "c": self._c})
        self._context = frame[-CONTEXT_SAMPLES:]
        return float(np.squeeze(out))
