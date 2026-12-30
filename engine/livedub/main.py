"""engine の入口。

livedub-engine [--port N]             サーバーを起動する（使ったポートを標準出力の1行目に PORT=N で出す）
livedub-engine --source file --file X  ファイルを実時間で流し、訳して読み上げる（サーバーは起動しない）
livedub-engine report                 セッションの遅れと内訳（M1）
livedub-engine voice                  保存した読み上げの音声を、1本の WAV にする
livedub-engine subtitles --format F   字幕を書き出す（srt-ja、srt-en、srt-both、md）
livedub-engine retranslate --session N  評価する文を、いまの設定で訳し直す（M5）
livedub-engine check                  疎通確認
livedub-engine bench asr|llm|tts|all  エンジン単体の速さを測る
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
from pathlib import Path

from .carry_over import CarryOverError, carry_over
from .config import Config, ConfigError, load_config
from .engines.base import EngineError
from .exports import ExportError
from .settings import read_saved


def floats(text: str) -> list[float]:
    values = [float(x) for x in text.split(",")]
    if not values or min(values) <= 0:
        raise argparse.ArgumentTypeError("0 より大きい数をカンマ区切りで指定してください")
    return values


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="livedub-engine")
    p.add_argument("--config", type=Path, help="設定ファイル（省略時は config/livedub.example.toml）")
    p.add_argument("--port", type=int, default=0, help="0 なら空いているポートを使う")
    p.add_argument("--set", action="append", default=[], metavar="項目=値", help="設定を1つ上書き（例 asr.partial_enabled=false）")
    p.add_argument("--source", choices=["file"], help="サーバーを起動せず、入力を最後まで流して終わる")
    p.add_argument("--file", type=Path, help="--source file で流す音声・動画")
    p.add_argument("--mute", action="store_true", help="音を出さず、再生にかかる時間だけ進める（測定用）")
    p.add_argument("--max-sec", type=float, help="はじめの何秒だけを流すか")
    p.add_argument("--note", default="", help="記録に残すメモ")
    sub = p.add_subparsers(dest="command")
    rep = sub.add_parser("report", help="セッションの遅れと内訳（M1）")
    rep.add_argument("--session", type=int, help="省略時は直近")
    voice = sub.add_parser("voice", help="保存した読み上げの音声を、読み上げた時刻どおりに並べて1本の WAV にする")
    voice.add_argument("--session", type=int, help="省略時は直近")
    text = sub.add_parser("subtitles", help="字幕を SRT か Markdown で書き出す")
    text.add_argument("--session", type=int, help="省略時は直近")
    text.add_argument("--format", choices=["srt-ja", "srt-en", "srt-both", "md"], default="srt-ja")
    again = sub.add_parser("retranslate", help="測定画面で点を付ける文を、いまの設定で訳し直す（M5）")
    again.add_argument("--session", type=int, required=True)
    again.add_argument("--think", default="auto", help="カンマ区切り（例 low,medium）")
    again.add_argument("--mode", default="full,summary", help="full（通常の訳）、summary（要約訳）。カンマ区切り")
    carry = sub.add_parser("carry-over", help="別の場所の記録（履歴、設定、用語集、保存した音声）をコピーする。元は残す")
    carry.add_argument("--from", dest="source_dir", type=Path, required=True, metavar="フォルダー")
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
    # 音を送ってくる Rust は受信をしないので、生存確認（ping）に答えず 40 秒で切られてしまう。
    # 相手は同じ PC の中だけで、落ちれば接続も切れるので、生存確認は要らない
    uvicorn.Server(uvicorn.Config(create_app(config), log_config=log_config(), ws_ping_interval=None)).run(sockets=[sock])
    return 0


def run_file(config: Config, args: argparse.Namespace) -> int:
    import threading

    from .bench import restore_llm
    from .clock import Clock
    from .engines import create_engines
    from .pipeline.runner import Session
    from .pipeline.vad import SileroVad
    from .playback import MutePlayer, SoundPlayer
    from .report import report
    from .sources.file import SAMPLE_RATE, FileSource, read_audio
    from .store import open_store

    if args.file is None:
        raise ConfigError("--file で音声・動画を指定してください")
    audio = read_audio(args.file)
    if args.max_sec:
        audio = audio[:int(args.max_sec * SAMPLE_RATE)]
    clock = Clock()

    def show(e: dict) -> None:
        now = f"{clock.now_ms() / 1000:7.1f}"
        if e["type"] == "source":
            print(f"{now}  EN{e['id']:<4}{e['text']}", flush=True)
        elif e["type"] == "translation":
            mark = {"full": "", "summary": "［要約］"}.get(e["mode"], f"［{e.get('message', '')}］")
            print(f"{now}  JA{e['id']:<4}{mark}{e['text']}", flush=True)
        elif e["type"] == "lag":
            print(f"{now}    読み上げ {e['id']}  遅れ {e['lag_sec']:.1f} 秒  たまり {e['backlog_sec']:.1f} 秒", flush=True)
        elif e["type"] == "speaking" and e["event"] in ("skipped", "unspoken"):
            print(f"{now}    読み上げを省略 {e['id']}", flush=True)
        elif e["type"] in ("status", "error"):
            print(f"{now}  ! {e['message'] or e['engine'] + ' が戻りました'}", flush=True)

    store = open_store(config)
    player = MutePlayer(clock) if args.mute else SoundPlayer(clock, config["tts"]["output_device"])
    engines = create_engines(config)
    try:
        with restore_llm(config):
            session = Session(config, engines, FileSource(audio, args.file.name, config["capture"]["frame_ms"]),
                              SileroVad(), player, store, clock, show, args.note)
            print("モデルを準備しています…", flush=True)
            session.prepare()
            failed: list[BaseException] = []

            def work() -> None:
                try:
                    session.run()
                except Exception as e:
                    failed.append(e)

            t = threading.Thread(target=work, daemon=True)
            t.start()
            try:
                while t.is_alive():
                    t.join(0.2)  # Ctrl+C を受け取れるように、短く区切って待つ
            except KeyboardInterrupt:
                print("止めています…", flush=True)
                session.stop()
                t.join()
            if failed:
                raise failed[0]
        print("\n" + report(store, session.id))
    finally:
        player.close()
        engines.close()
        store.close()
    return 0


def run_retranslate(config: Config, args: argparse.Namespace) -> int:
    from . import bench
    from .history import find_session
    from .measure import TRANSLATED, retranslate
    from .store import open_store

    modes = args.mode.split(",")
    if not set(modes) <= set(TRANSLATED):
        raise ConfigError("--mode には full と summary を指定してください")
    store = open_store(config)
    try:
        find_session(store, args.session)
        with bench.restore_llm(config):
            for setting in args.think.split(","):
                llm, think = bench.load_llm(config, setting)
                try:
                    done, failed = retranslate(config, store, args.session, llm, str(think).lower(), modes)
                finally:
                    llm.close()
                print(f"{config['llm']['model']}・think {str(think).lower()}：{done} 件を訳し直しました"
                      + (f"（訳せなかった {len(failed)} 件：{'、'.join(sorted(set(failed)))}）" if failed else ""), flush=True)
    finally:
        store.close()
    print("測定画面でこのセッションを開くと、続けて点を付けられます")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty() and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config, args.set)
        if args.command == "carry-over":
            carry_over(args.source_dir, config.data_dir)
            return 0
        config = load_config(args.config, args.set, read_saved(config.data_dir / "livedub.sqlite"))
        if args.command == "check":
            from .check import run_checks, to_json, to_text

            items = run_checks(config)
            result = to_json(items)
            print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else to_text(items))
            return 0 if result["ok"] else 1
        if args.command == "bench":
            from . import bench

            return bench.run(config, args)
        if args.command == "retranslate":
            return run_retranslate(config, args)
        if args.command == "report":
            from .report import report
            from .store import Store

            store = Store(config.data_dir / "livedub.sqlite")
            try:
                print(report(store, args.session))
            finally:
                store.close()
            return 0
        if args.command == "voice":
            from .recording import export_voice
            from .store import Store

            store = Store(config.data_dir / "livedub.sqlite")
            try:
                r = export_voice(config, store, args.session)
            finally:
                store.close()
            print(f"{r.path}\n{r.sec:.1f} 秒、{r.sentences} 文" + (f"（音声がない文 {r.missing}）" if r.missing else ""))
            return 0
        if args.command == "subtitles":
            from .history import export_subtitles
            from .store import Store

            store = Store(config.data_dir / "livedub.sqlite")
            try:
                last = args.session or (store.session() or {"id": 0})["id"]
                print(export_subtitles(config, store, last, args.format))
            finally:
                store.close()
            return 0
        if args.source:
            return run_file(config, args)
        return serve(config, args.port)
    except (ConfigError, EngineError, ExportError, CarryOverError) as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
