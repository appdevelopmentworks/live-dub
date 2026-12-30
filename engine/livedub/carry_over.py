"""別の場所にある記録を引き継ぐ。インストール版をはじめて開いたとき、開発版の記録をコピーするのに使う。"""

from __future__ import annotations

import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

DB = "livedub.sqlite"


class CarryOverError(Exception):
    """引き継げなかった理由。"""


def carry_over(source: Path, target: Path) -> None:
    """履歴・設定・用語集・保存した音声・小窓の位置をコピーする。元のファイルは変えない。

    記録の本体（DB）は最後に置く。途中で失敗しても、引き継いでいない状態のままなので、もう一度試せる。
    """
    if not (source / DB).is_file():
        raise CarryOverError(f"記録が見つかりません: {source}")
    if (target / DB).exists():
        raise CarryOverError(f"すでに記録があります: {target}")
    part = target / f"{DB}.part"
    try:
        target.mkdir(parents=True, exist_ok=True)
        part.unlink(missing_ok=True)
        # ファイルのコピーでは、まだ -wal の側にある分が抜ける。開いたままでも読めるように、読み取り専用で開く
        with closing(sqlite3.connect(f"{(source / DB).resolve().as_uri()}?mode=ro", uri=True)) as old, closing(sqlite3.connect(part)) as new:
            old.backup(new)
        if (source / "sessions").is_dir():
            shutil.copytree(source / "sessions", target / "sessions", dirs_exist_ok=True)
        if (source / "overlay.json").is_file():
            shutil.copy2(source / "overlay.json", target / "overlay.json")
        part.rename(target / DB)
    except (OSError, shutil.Error, sqlite3.Error) as e:
        raise CarryOverError(f"記録をコピーできませんでした: {e}") from e
