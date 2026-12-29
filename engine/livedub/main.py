"""engine の入口。

livedub-engine [--port N]             サーバーを起動する（使ったポートを標準出力の1行目に PORT=N で出す）
livedub-engine check                  疎通確認
livedub-engine bench asr|llm|tts|all  エンジン単体の速さを測る
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
from pathlib import Path

from .config import Config, ConfigError, load_config
from .engines.base import EngineError


def floats(text: str) -> list[float]:
    values = [float(x) for x in text.split(",")]
    if not values or min(values) <= 0:
        raise argparse.ArgumentTypeError("0 より大きい数をカンマ区切りで指定してください")
    return values


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="livedub-engine")
    p.add_argument("--config", type=Path, help="設定ファイル（省略時は config/livedub.example.toml）")
    p.add_argument("--port", type=int, default=0, help="0 なら空いているポートを使う")
    sub = p.add_subparsers(dest="command")
    check = sub.add_parser("check", help="GPU、faster-whisper、Ollama、AivisSpeech を確かめる")
    check.add_argument("--json", action="store_true")
    kinds = sub.add_parser("bench", help="エンジンの速さを測る").add_subparsers(dest="kind", required=True)

    asr = kinds.add_parser("asr")
    asr.add_argument("--file", type=Path, required=True, help="英語の音声・動画")
    asr.add_argument("--chunks", type=floats, default=[3, 5, 8], help="区切りの秒数")
    asr.add_argument("--model")
    asr.add_argument("--compute-type")

    llm = kinds.add_parser("llm")
    llm.add_argument("--sentences", type=Path, required=True)
    llm.add_argument("--think", default="auto", help="カンマ区切り（例 low,false）")

    tts = kinds.add_parser("tts")
    tts.add_argument("--sentences", type=Path, required=True)
    tts.add_argument("--speeds", type=floats, default=[1.0, 1.25, 1.5])
    tts.add_argument("--label", default="", help="記録に残す名前（例 cpu、gpu）")

    every = kinds.add_parser("all", help="3つを同時に動かす")
    every.add_argument("--file", type=Path, required=True)
    every.add_argument("--label", default="")
    return p


def log_config() -> dict:
    """uvicorn のログを全部標準エラーへ（標準出力は PORT= の行だけにする）。"""
    import copy

    from uvicorn.config import LOGGING_CONFIG

    cfg = copy.deepcopy(LOGGING_CONFIG)
    for handler in cfg["handlers"].values():
        handler["stream"] = "ext://sys.stderr"
    return cfg


def serve(config: Config, port: int) -> int:
    import uvicorn

    from .api.routes import create_app

    sock = socket.socket()
    sock.bind((config["server"]["host"], port))
    sock.listen()  # PORT= を見た相手がすぐつないでも断られないように、先に受け付けを始める
    print(f"PORT={sock.getsockname()[1]}", flush=True)
    uvicorn.Server(uvicorn.Config(create_app(config), log_config=log_config())).run(sockets=[sock])
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty() and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config)
        if args.command == "check":
            from .check import run_checks, to_json, to_text

            items = run_checks(config)
            result = to_json(items)
            print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else to_text(items))
            return 0 if result["ok"] else 1
        if args.command == "bench":
            from . import bench

            return bench.run(config, args)
        return serve(config, args.port)
    except (ConfigError, EngineError) as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
