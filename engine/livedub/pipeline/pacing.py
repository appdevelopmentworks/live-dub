"""遅れの制御（docs/pipeline.md §9）。たまりと遅れの見込みから、段階と読む速さを決める。"""

from __future__ import annotations

from typing import Any

NORMAL, FASTER, SUMMARY, SKIP = range(4)


class Pacer:
    def __init__(self, pacing: dict[str, Any], base_speed: float, max_speed: float):
        self._cfg = pacing
        self.set_speeds(base_speed, max_speed)
        self.level = NORMAL
        self._calm = 0  # 今の段階の条件を下回った文が続いた数
        self._skipping = False

    def set_speeds(self, base_speed: float, max_speed: float) -> None:
        """最大が基本より小さければ、基本の速さのまま読む（急ぐほど遅くなるのを防ぐ）。"""
        self._base, self._max = base_speed, max(base_speed, max_speed)

    def _target(self, backlog_sec: float, lag_sec: float) -> int:
        c = self._cfg
        if c["skip_enabled"] and lag_sec > c["max_lag_sec"]:
            return SKIP
        if lag_sec > c["summary_lag_sec"] or backlog_sec > c["summary_backlog_sec"]:
            return SUMMARY
        return FASTER if backlog_sec > c["speedup_backlog_sec"] else NORMAL

    def update(self, backlog_sec: float, lag_sec: float) -> float:
        """次に読む文について1回呼ぶ。読む速さを返す。上げるのはすぐ、戻すのは続けて落ち着いてから1段ずつ。"""
        target = self._target(backlog_sec, lag_sec)
        if target >= self.level:
            self.level, self._calm = target, 0
        else:
            self._calm += 1
            if self._calm >= self._cfg["recover_after_utterances"]:
                self.level, self._calm = self.level - 1, 0
        if self.level >= SUMMARY:
            return self._max
        if self.level == FASTER:
            extra = max(0.0, backlog_sec - self._cfg["speedup_backlog_sec"]) * self._cfg["speedup_step_per_sec"]
            return min(self._max, self._base + extra)
        return self._base

    def should_skip(self, lag_sec: float) -> bool:
        """まだ合成していない古い文を飛ばすか。いちど飛ばし始めたら、遅れが十分減るまで続ける。"""
        limit = self._cfg["skip_target_lag_sec"] if self._skipping else self._cfg["max_lag_sec"]
        self._skipping = self._cfg["skip_enabled"] and lag_sec > limit
        if self._skipping:
            self.level, self._calm = SKIP, 0
        return self._skipping
