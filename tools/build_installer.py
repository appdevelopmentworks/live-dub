"""Windows 用のインストーラーを作る。リポジトリの直下で `uv run --no-project tools/build_installer.py`。

Python 本体と部品、engine、設定を、リポジトリと同じ並びで1つのフォルダーに集め（pack）、動くことを確かめてから、
Tauri に渡す。文字起こしのモデル、Ollama、AivisSpeech は入れない（はじめて開いたときに案内する）。
部品は uv のキャッシュから、なければ uv.lock に書いてある版を PyPI から取る（`uv sync` と同じ）。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "apps" / "desktop"
PACK = DESKTOP / "src-tauri" / "target" / "pack"
PYTHON = "3.12"
# 動かすのに要らないもの（画面の部品、テスト、開発用）
NOT_NEEDED = ("__pycache__", "site-packages", "test", "tkinter", "idlelib", "turtledemo", "ensurepip", "tcl", "include", "libs", "Scripts",
              "EXTERNALLY-MANAGED", "_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "*.pdb")


def run(*command: str | Path, cwd: Path = ROOT) -> str:
    done = subprocess.run([str(c) for c in command], cwd=cwd, stdout=subprocess.PIPE, encoding="utf-8")
    if done.returncode:
        sys.exit(f"失敗しました: {' '.join(str(c) for c in command)}")
    return done.stdout


def pack() -> None:
    shutil.rmtree(PACK, ignore_errors=True)
    PACK.mkdir(parents=True)
    source = Path(run("uv", "python", "find", "--no-project", "--managed-python", PYTHON).strip()).parent
    shutil.copytree(source, PACK / "python", ignore=shutil.ignore_patterns(*NOT_NEEDED))
    python, site = PACK / "python" / "python.exe", PACK / "python" / "Lib" / "site-packages"

    needs = PACK / "requirements.txt"
    needs.write_text(run("uv", "export", "--quiet", "--frozen", "--no-dev", "--no-emit-project", cwd=ROOT / "engine"), encoding="utf-8")
    run("uv", "pip", "install", "--quiet", "--link-mode", "copy", "--require-hashes", "--python", python, "--target", site, "-r", needs)
    needs.unlink()

    shutil.copytree(ROOT / "engine" / "livedub", PACK / "engine" / "livedub", ignore=shutil.ignore_patterns("__pycache__"))
    (PACK / "config").mkdir()
    shutil.copy2(ROOT / "config" / "livedub.example.toml", PACK / "config")
    (site / "livedub.pth").write_text("../../../engine\n", encoding="utf-8")
    # 先に全部コンパイルしておく（インストール先に、あとから書き込まないように）
    run(python, "-I", "-m", "compileall", "-q", "-j", "4", "--invalidation-mode", "unchecked-hash", PACK / "python" / "Lib", PACK / "engine")


def try_out() -> None:
    """集めたものだけで engine が動き、GPU の部品を読めることを確かめる。"""
    python = PACK / "python" / "python.exe"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as data:
        command = [str(python), "-I", "-B", "-X", "utf8", "-m", "livedub.main", "--set", f"app.data_dir={data}", "--port", "0"]
        engine = subprocess.Popen(command, cwd=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8")
        try:
            line = engine.stdout.readline().strip()
            if not line.startswith("PORT="):
                sys.exit("集めたものでは engine が動きません")
            with urllib.request.urlopen(f"http://127.0.0.1:{line[5:]}/api/setup", timeout=30) as r:
                gpu = json.load(r)["gpu"]
            print(f"engine が動きました。GPU：{gpu['detail']}")
            if not gpu["ok"]:
                sys.exit(gpu["fix"])
        finally:
            engine.kill()
            engine.wait()


def main() -> None:
    parser = argparse.ArgumentParser(description="Windows 用のインストーラーを作る")
    parser.add_argument("--pack-only", action="store_true", help="部品を集めて、動くかを確かめるところまで")
    args = parser.parse_args()
    if sys.platform != "win32":
        sys.exit("Windows で実行してください")
    start = time.monotonic()
    pack()
    try_out()
    files = [f for f in PACK.rglob("*") if f.is_file()]
    print(f"集めたもの：{len(files)} 個、{sum(f.stat().st_size for f in files) / 1e9:.2f} GB（{time.monotonic() - start:.0f} 秒）", flush=True)
    if args.pack_only:
        return
    npx = shutil.which("npx") or sys.exit("Node.js が要ります")
    subprocess.run([npx, "tauri", "build", "--config", "src-tauri/tauri.bundle.conf.json"], cwd=DESKTOP, check=True)
    for f in (DESKTOP / "src-tauri" / "target" / "release" / "bundle" / "nsis").glob("*.exe"):
        print(f"{f}（{f.stat().st_size / 1e9:.2f} GB）")


if __name__ == "__main__":
    main()
