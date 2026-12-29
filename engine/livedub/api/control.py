"""元の音を下げる合図（/ws/control、docs/architecture.md §4.2）。画面への知らせから、Rust に要るものだけを取り出す。"""

from __future__ import annotations

from typing import Any


class Cue:
    """読み上げの声が出ている間だけ「読んでいる」とみなす。一時停止の間は元の音を戻す。"""

    def __init__(self) -> None:
        self._utt: int | None = None  # いま読んでいる文
        self._paused = False

    def feed(self, event: dict[str, Any]) -> dict[str, Any] | None:
        if event["type"] == "speaking":
            if event["event"] == "start":
                self._utt = event["id"]
                return self._message("tts_start", self._utt)
            if event["id"] == self._utt:
                ended, self._utt = self._utt, None
                return self._message("tts_end", ended)
        elif event["type"] == "paused" and event["paused"] != self._paused:
            self._paused = event["paused"]
            if self._utt is not None:
                return {"type": "tts_end" if self._paused else "tts_start", "utt": self._utt}
        return None

    def _message(self, kind: str, utt: int) -> dict[str, Any] | None:
        return None if self._paused else {"type": kind, "utt": utt}
