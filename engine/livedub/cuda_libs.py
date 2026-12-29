"""cuBLAS の DLL を先に読み込む（Windows だけ）。

CTranslate2 は GPU を使うときに `cublas64_12.dll` を名前だけで探す。pip で入れた
`nvidia-cublas-cu12` の置き場所は探す範囲に入らないので、絶対パスで先に読み込んでおく。
同じ名前の DLL が読み込み済みなら、Windows はそれを使う。
"""

from __future__ import annotations

import ctypes
import importlib.util
import sys
from pathlib import Path

CUBLAS_DLL = "cublas64_12.dll"

_loaded: Path | None = None


class CudaLibraryError(RuntimeError):
    """cuBLAS が見つからない、または読み込めない。"""


def find_cublas() -> Path:
    spec = importlib.util.find_spec("nvidia")
    for root in (spec.submodule_search_locations or []) if spec else []:
        dll = Path(root) / "cublas" / "bin" / CUBLAS_DLL
        if dll.is_file():
            return dll
    raise CudaLibraryError(f"{CUBLAS_DLL} が見つかりません。engine フォルダで uv sync を実行してください")


def preload_cublas() -> Path | None:
    """読み込んだ DLL の場所を返す。Windows 以外では何もせず None を返す。"""
    global _loaded
    if sys.platform != "win32":
        return None
    if _loaded is None:
        dll = find_cublas()
        try:
            ctypes.CDLL(str(dll))
        except OSError as e:
            raise CudaLibraryError(f"{dll} を読み込めません: {e}") from e
        _loaded = dll
    return _loaded
