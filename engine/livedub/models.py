"""文字起こしのモデル：この PC にあるかの確認と、Hugging Face からのダウンロード。

外へ通信するのは download だけ。設定画面で本人が「ダウンロード」を押したときに、別のプロセスとして動かす
（やめるときは、プロセスごと止めて、途中のファイルを消す。次は、はじめから取り直す）。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .config import Config
from .engines import asr_engine
from .engines.base import EngineError


@dataclass(frozen=True)
class Choice:
    repo: str
    size_gb: float  # ダウンロードの大きさ
    vram_gb: float | None  # 使う GPU のメモリ（float16 の実測。docs/measurements.md）。None はまだ測っていない


# 名前はどのエンジンでも同じにする（設定をそのまま使えるように）
CHOICES = {
    "faster_whisper": {
        "large-v3": Choice("Systran/faster-whisper-large-v3", 3.1, 3.7),
        "large-v3-turbo": Choice("mobiuslabsgmbh/faster-whisper-large-v3-turbo", 1.6, 2.1),
    },
    "mlx_whisper": {
        "large-v3": Choice("mlx-community/whisper-large-v3-mlx", 3.1, None),
        "large-v3-turbo": Choice("mlx-community/whisper-large-v3-turbo", 1.6, None),
    },
}
NAMES = tuple(CHOICES["faster_whisper"])
# それぞれのエンジンが読むファイルだけ
FILES = {
    "faster_whisper": ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"],
    "mlx_whisper": ["config.json", "weights.safetensors", "weights.npz"],
}
WEIGHTS = {"faster_whisper": ("model.bin",), "mlx_whisper": ("weights.safetensors", "weights.npz")}
# ログイン情報と利用状況を送らない。Xet（分割して取る方式）は、進み具合の出方を確かめていないので使わない
CHILD_ENV = {"HF_HUB_DISABLE_TELEMETRY": "1", "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1", "HF_HUB_DISABLE_XET": "1", "PYTHONUTF8": "1"}

STOP_WAIT_SEC = 3.0


def folder(name: str, engine: str) -> Path | None:
    """この PC にあるモデルのフォルダー。なければ None。通信はしない。"""
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    try:
        if name in CHOICES[engine]:
            path = snapshot_download(CHOICES[engine][name].repo, allow_patterns=FILES[engine], local_files_only=True)
        elif engine != "faster_whisper":
            path = name
        else:  # 設定ファイルに直接書いたモデル
            from faster_whisper.utils import download_model

            path = name if Path(name).is_dir() else download_model(name, local_files_only=True)
    except (LocalEntryNotFoundError, ValueError):
        return None
    return Path(path) if any((Path(path) / f).is_file() for f in WEIGHTS[engine]) else None


def installed(name: str, engine: str = "faster_whisper") -> bool:
    return folder(name, engine) is not None


def free_bytes() -> int:
    from huggingface_hub.constants import HF_HUB_CACHE

    folder = Path(HF_HUB_CACHE)
    while not folder.exists() and folder != folder.parent:  # まだ作られていないことがある
        folder = folder.parent
    return shutil.disk_usage(folder).free


def clean_up(repo: str, wait_sec: float = 0) -> None:
    """途中で止めたダウンロードの残り（大きいと 3GB）を消す。

    huggingface_hub 2.8 は、途中のファイルをプロセスごとに別の名前（元の名前.8桁.incomplete）で作り、続きには使わない。
    だれかがいま書いているものは、開かれているので Windows が消させない。wait_sec は、それが終わるのを待つ長さ
    （.venv の python.exe は本体を別のプロセスで動かすので、止めた直後はまだ開かれていることがある）。
    """
    from huggingface_hub.constants import HF_HUB_CACHE
    from huggingface_hub.file_download import repo_folder_name

    blobs = Path(HF_HUB_CACHE) / repo_folder_name(repo_id=repo, repo_type="model") / "blobs"
    end = time.monotonic() + wait_sec
    while True:
        left = 0
        for f in blobs.glob(f"*.{'[0-9a-f]' * 8}.incomplete"):
            try:
                f.unlink(missing_ok=True)
            except OSError:
                left += 1
        if not left or time.monotonic() >= end:
            return
        time.sleep(0.05)


class Downloader:
    """同時に1つだけ。state は画面にそのまま渡す。"""

    def __init__(self, engine: str = "faster_whisper") -> None:
        self.state: dict[str, Any] | None = None
        self._engine = engine
        self._child: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()

    def start(self, name: str) -> None:
        choice = CHOICES[self._engine].get(name)
        if choice is None:
            raise EngineError(f"選べないモデルです: {name}")
        need = choice.size_gb
        if (free := free_bytes() / 1e9) < need:
            raise EngineError(f"ディスクの空きが足りません（{need} GB 要りますが、空きは {free:.1f} GB です）")
        with self._lock:
            if self._child:
                raise EngineError("いまダウンロードしています。終わってから試してください")
            clean_up(choice.repo)
            child = self._child = subprocess.Popen(
                [sys.executable, "-m", "livedub.models", name, self._engine], env={**os.environ, **CHILD_ENV}, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.state = {"name": name, "status": "running", "done": 0, "total": round(need * 1e9), "message": ""}
        threading.Thread(target=self._watch, args=(child, self.state), daemon=True).start()

    def _watch(self, child: subprocess.Popen[str], state: dict[str, Any]) -> None:
        end = {"status": "failed", "message": "ダウンロードが途中で止まりました"}
        for line in child.stdout:
            news = json.loads(line)
            if "status" in news:
                end = news
            else:
                state |= news
        child.wait()  # 終わりきってから知らせる（すぐやり直せるように）
        with self._lock:
            if self._child is child:  # やめたときは、もう外れている
                self._child = None
                state |= end

    def cancel(self) -> None:
        with self._lock:
            child, state, self._child, self.state = self._child, self.state, None, None
            if child and state:
                child.kill()
                child.wait()
                clean_up(CHOICES[self._engine][state["name"]].repo, STOP_WAIT_SEC)

    close = cancel


def view(config: Config, downloader: Downloader) -> dict[str, Any]:
    current, engine = config["asr"]["model"], asr_engine(config["asr"])
    found = [{"name": n, "installed": installed(n, engine)} | {k: v for k, v in asdict(c).items() if k != "repo"}
             for n, c in CHOICES[engine].items()]
    if current not in NAMES:
        found.append({"name": current, "installed": installed(current, engine), "size_gb": None, "vram_gb": None})
    return {"current": current, "models": found, "download": downloader.state}


def download(name: str, engine: str = "faster_whisper") -> int:
    """別のプロセスの中身。進み具合を1行ずつ JSON で出す。"""
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import DryRunError, LocalEntryNotFoundError
    from tqdm import tqdm

    what = {"repo_id": CHOICES[engine][name].repo, "allow_patterns": FILES[engine], "token": False}
    bars: list[Any] = []
    total = have = 0

    def report(**extra: Any) -> None:
        done = min(total, have + round(max((b.n for b in bars), default=0)))
        print(json.dumps(({"done": done, "total": total} if total else {}) | extra, ensure_ascii=False), flush=True)

    class Silent(tqdm):
        """画面には描かず、受け取ったバイト数だけを数える。"""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs.pop("name", None)
            super().__init__(*args, **kwargs)
            if kwargs.get("unit") == "B":
                bars.append(self)

        def display(self, *args: Any, **kwargs: Any) -> None:
            pass

        def update(self, n: float | None = 1) -> bool | None:
            shown = super().update(n)
            if total:  # 大きさを確かめている間は出さない
                report()  # 10MB ごとにしか呼ばれないので、間引かない
            return shown

    try:
        # 全体の大きさを先に確かめる（取りながら数えると、小さいファイルだけの間に 100% と出てしまう）
        files = snapshot_download(**what, tqdm_class=Silent, dry_run=True)
        bars.clear()
        total = sum(f.file_size or 0 for f in files)
        have = sum(f.file_size or 0 for f in files if not f.will_download)
        snapshot_download(**what, tqdm_class=Silent)
    except (LocalEntryNotFoundError, DryRunError):
        report(status="failed", message="Hugging Face につながりません。インターネットの接続を確かめて、もう一度試してください")
        return 1
    except Exception as e:
        report(status="failed", message=f"ダウンロードできませんでした: {(str(e).splitlines() or [type(e).__name__])[0]}")
        return 1
    have = total
    report(status="done", message="")
    return 0


if __name__ == "__main__":
    sys.exit(download(*sys.argv[1:]))
