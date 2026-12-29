"""エンジン単体の速さを測る（docs/measurement.md M2）。

最初の1回は温めるために捨てる。結果は表で出し、1件ごとの値を data/bench/ に JSON で残す。
"""

from __future__ import annotations

import json
import statistics
import threading
import time
from argparse import Namespace
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from .config import REPO_ROOT, Config
from .engines.asr_faster_whisper import SAMPLE_RATE, FasterWhisperAsr
from .engines.base import EngineError, LlmResult
from .engines.llm_ollama import OllamaLlm, choose_think
from .engines.tts_voicevox_compat import VoicevoxCompatTts, pick_style
from .gpu import PeakVram, gpu_info
from .pipeline.translate import budget_chars, build_messages

SENTENCES_EN = REPO_ROOT / "tools" / "bench_sentences_en.txt"
SENTENCES_JA = REPO_ROOT / "tools" / "bench_sentences_ja.txt"


def percentile(values: Sequence[float], q: float) -> float:
    """小さい順に並べて q の位置にある値（間は直線でつなぐ）。"""
    return float(np.percentile(values, q * 100))


def summarize(values: Sequence[float]) -> dict[str, float]:
    if not values:
        raise EngineError("測れた値が1つもありません")
    return {"median": statistics.median(values), "p90": percentile(values, 0.9), "max": max(values), "n": len(values)}


def table(header: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    def cell(v: Any) -> str:
        return f"{v:.2f}" if isinstance(v, float) else str(v)
    return "\n".join("| " + " | ".join(r) + " |" for r in
                     [list(header), ["---"] * len(header), *([cell(v) for v in row] for row in rows)])


def rms_dbfs(audio: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(audio)))) if len(audio) else 0.0
    return 20 * np.log10(rms) if rms > 0 else float("-inf")


def cut_chunks(audio: np.ndarray, sec: float, count: int, min_dbfs: float) -> list[np.ndarray]:
    """音全体から同じ間隔で count 個を切り出す。静かすぎる所は飛ばす。"""
    size = round(sec * SAMPLE_RATE)
    if len(audio) < size:
        return []
    starts = np.unique(np.linspace(0, len(audio) - size, count).astype(int))
    return [c for c in (audio[s:s + size] for s in starts) if rms_dbfs(c) >= min_dbfs]


def read_sentences(path: Path) -> list[str]:
    try:
        lines = [s.strip() for s in path.read_text(encoding="utf-8").splitlines()]
    except OSError as e:
        raise EngineError(f"文のファイルを読めません: {path}") from e
    found = [s for s in lines if s]
    if not found:
        raise EngineError(f"文が1つもありません: {path}")
    return found


def read_audio(path: Path) -> np.ndarray:
    from faster_whisper import decode_audio

    if not path.is_file():
        raise EngineError(f"音声ファイルがありません: {path}")
    return decode_audio(str(path), sampling_rate=SAMPLE_RATE)


def save(config: Config, kind: str, payload: dict[str, Any]) -> Path:
    out = config.data_dir / "bench"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{datetime.now():%Y%m%d-%H%M%S}-{kind}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def timed(fn: Callable[[], Any]) -> tuple[float, Any]:
    start = time.perf_counter()
    result = fn()
    return time.perf_counter() - start, result


# ---- 文字起こし


def bench_asr(config: Config, args: Namespace) -> None:
    cfg = {**config["asr"], **{k: v for k, v in
                               {"model": args.model, "compute_type": args.compute_type}.items() if v}}
    audio, b = read_audio(args.file), config["bench"]
    before = gpu_info().used_mib
    engine = FasterWhisperAsr(cfg)
    rows, detail = [], []
    with PeakVram(b["vram_poll_sec"]) as vram:
        load_sec, _ = timed(engine.load)
        try:
            for sec in args.chunks:
                chunks = cut_chunks(audio, sec, b["asr_samples"], cfg["drop_min_rms_dbfs"])
                if not chunks:
                    raise EngineError(f"{sec} 秒の区切りを取れません（音声が短いか、静かすぎます）")
                engine.transcribe(chunks[0])
                runs = [timed(lambda c=c: engine.transcribe(c)) for c in chunks]
                s = summarize([t for t, _ in runs])
                rows.append([f"{sec:g}秒", s["n"], s["median"], s["p90"], s["max"]])
                detail += [{"chunk_sec": sec, "sec": t, "text": r.text, "avg_logprob": r.avg_logprob,
                            "no_speech_prob": r.no_speech_prob} for t, r in runs]
        finally:
            engine.close()
    print(f"\n文字起こし {cfg['model']}・{cfg['compute_type']}・beam {cfg['beam_size']}"
          f"（読み込み {load_sec:.1f} 秒、VRAM の増え方 最大 {(vram.peak_mib - before) / 1024:.1f} GB）")
    print(table(["区切り", "回数", "中央値(秒)", "9割(秒)", "最大(秒)"], rows))
    print("保存:", save(config, "asr", {"model": cfg["model"], "compute_type": cfg["compute_type"], "load_sec": load_sec,
                                       "vram_mib": vram.peak_mib - before, "runs": detail}))


# ---- 翻訳


def llm_messages(config: Config, sentence: str) -> list[dict[str, str]]:
    sec = len(sentence.split()) / config["bench"]["en_words_per_sec"]
    budget = budget_chars(sec, config["tts"]["base_speed"], config["llm"])
    return build_messages(sentence, budget, config["llm"], glossary=config.data.get("glossary", []))


@contextmanager
def restore_llm(config: Config) -> Iterator[bool]:
    """もともと載っていなかったなら、終わったあとに降ろす（keep_alive = -1 だと載ったままになるため）。"""
    client = OllamaLlm(config["llm"], None)
    try:
        was_loaded = client.is_loaded()
        try:
            yield was_loaded
        finally:
            if not was_loaded:
                client.unload(config["bench"]["load_timeout_sec"])
    finally:
        client.close()


def load_llm(config: Config, setting: str) -> tuple[OllamaLlm, str | bool | None]:
    """モデルを載せて温めたものを返す。"""
    probe = OllamaLlm(config["llm"], None)
    try:
        think = choose_think(setting, probe.thinking().get("values", []))
    finally:
        probe.close()
    engine = OllamaLlm(config["llm"], think)
    engine.warm_up(config["bench"]["load_timeout_sec"])
    engine.generate(llm_messages(config, "Hello, everyone."))
    return engine, think


def bench_llm(config: Config, args: Namespace) -> None:
    sentences = read_sentences(args.sentences)
    before = gpu_info().used_mib
    rows, detail = [], []
    with restore_llm(config) as was_loaded, PeakVram(config["bench"]["vram_poll_sec"]) as vram:
        for setting in args.think.split(","):
            engine, think = load_llm(config, setting)
            try:
                runs: list[tuple[str, LlmResult]] = [(s, engine.generate(llm_messages(config, s))) for s in sentences]
            finally:
                engine.close()
            first = summarize([r.first_token_sec for _, r in runs if r.first_token_sec is not None])
            texts = [r.first_text_sec for _, r in runs if r.first_text_sec is not None]
            total = summarize([r.total_sec for _, r in runs])
            rows.append([setting if setting == str(think).lower() else f"{setting}→{think}", len(runs), first["median"],
                         summarize(texts)["median"] if texts else "-", total["median"], total["p90"], total["max"],
                         round(statistics.median(r.tokens_per_sec for _, r in runs)),
                         round(statistics.median(r.output_tokens for _, r in runs)),
                         max(r.output_tokens for _, r in runs),
                         round(statistics.median(r.thinking_chars for _, r in runs)),
                         sum(r.truncated for _, r in runs), sum(not r.text.strip() for _, r in runs)])
            detail += [{"think": think, "en": s, **vars(r)} for s, r in runs]
    print(f"\n翻訳 {config['llm']['model']}（VRAM の増え方 "
          + ("測れない：先に載っていた" if was_loaded else f"最大 {(vram.peak_mib - before) / 1024:.1f} GB") + "）")
    print(table(["think", "文", "最初のトークン(秒)", "訳の1文字目(秒)", "終わり 中央値(秒)", "9割(秒)", "最大(秒)", "トークン/秒",
                 "出力トークン", "出力の最大", "考えた字数", "途中で切れた", "訳が空"], rows))
    print("保存:", save(config, "llm", {"model": config["llm"]["model"], "vram_mib": None if was_loaded else vram.peak_mib - before, "runs": detail}))


# ---- 読み上げ


def open_tts(config: Config, **overrides: Any) -> tuple[VoicevoxCompatTts, int, str]:
    cfg = {**config["tts"], **overrides}
    engine = VoicevoxCompatTts(cfg)
    s = pick_style(engine.styles(), cfg["speaker_name"], cfg["style_name"])
    engine.synthesize("準備ができました。", s.style_id, 1.0)
    return engine, s.style_id, f"{s.speaker_name}/{s.style_name}"


def bench_tts(config: Config, args: Namespace) -> None:
    sentences, b = read_sentences(args.sentences), config["bench"]
    engine, style, voice = open_tts(config)
    listen = config.data_dir / "bench" / f"{datetime.now():%Y%m%d-%H%M%S}-tts-{args.label or 'wav'}"
    listen.mkdir(parents=True, exist_ok=True)
    rows, detail = [], []
    for speed in args.speeds:
        runs = [(s, *timed(lambda s=s: engine.synthesize(s, style, speed))) for s in sentences]
        for i, (_, _, r) in enumerate(runs[:b["tts_listen_sentences"]], 1):
            (listen / f"{i:02}-x{speed:g}.wav").write_bytes(r.wav)
        sec, audio = summarize([t for _, t, _ in runs]), sum(r.audio_sec for _, _, r in runs)
        rows.append([f"{speed:g}倍", len(runs), sec["median"], sec["p90"], sec["max"],
                     statistics.median(r.audio_sec for _, _, r in runs),
                     statistics.median(t / r.audio_sec for _, t, r in runs), sum(len(s) for s, _, _ in runs) / audio])
        detail += [{"speed": speed, "text": s, "sec": t, "audio_sec": r.audio_sec} for s, t, r in runs]
    engine.close()

    # 前後の無音の設定が効くか（上書きしない場合と音の長さを比べる）
    plain, _, _ = open_tts(config, pre_phoneme_length=None, post_phoneme_length=None)
    edge = sentences[:b["tts_edge_sentences"]]
    base = {d["text"]: d["audio_sec"] for d in detail if d["speed"] == args.speeds[0]}
    diffs = [plain.synthesize(s, style, args.speeds[0]).audio_sec - base[s] for s in edge]
    plain.close()

    print(f"\n読み上げ {voice} {args.label}")
    print(table(["速さ", "文", "合成 中央値(秒)", "9割(秒)", "最大(秒)", "音の長さ 中央値(秒)", "合成÷音の長さ", "字/秒"], rows))
    print(f"前後の無音：エンジンの既定値は、設定値（{config['tts']['pre_phoneme_length']} / "
          f"{config['tts']['post_phoneme_length']} 秒）より 1文あたり {statistics.median(diffs):+.3f} 秒長い")
    print("聞き比べ用の WAV:", listen)
    print("保存:", save(config, "tts", {"voice": voice, "label": args.label, "edge_diff_sec": diffs, "runs": detail}))


# ---- 3つ同時


def run_for(seconds: float, call: Callable[[int], Any]) -> list[float]:
    times, end = [], time.perf_counter() + seconds
    while time.perf_counter() < end:
        times.append(timed(lambda: call(len(times)))[0])
    return times


def bench_all(config: Config, args: Namespace) -> None:
    b, audio = config["bench"], read_audio(args.file)
    en, ja = read_sentences(SENTENCES_EN), read_sentences(SENTENCES_JA)
    chunks = cut_chunks(audio, 5, b["asr_samples"], config["asr"]["drop_min_rms_dbfs"])
    if not chunks:
        raise EngineError("5 秒の区切りを取れません（音声が短いか、静かすぎます）")
    before = gpu_info()
    with restore_llm(config), PeakVram(b["vram_poll_sec"]) as vram:
        tts, style, voice = open_tts(config)
        asr = FasterWhisperAsr(config["asr"])
        asr.load()
        llm, _ = load_llm(config, config["llm"]["think"])
        calls: dict[str, Callable[[int], Any]] = {
            "文字起こし（5秒の区切り）": lambda i: asr.transcribe(chunks[i % len(chunks)]),
            "翻訳（1文）": lambda i: llm.generate(llm_messages(config, en[i % len(en)])),
            "読み上げ（1文）": lambda i: tts.synthesize(ja[i % len(ja)], style, config["tts"]["base_speed"]),
        }
        loaded = gpu_info().used_mib
        try:
            alone = {k: run_for(b["all_duration_sec"] / 2, f) for k, f in calls.items()}
            together, errors = {}, []

            def work(name: str, f: Callable[[int], Any]) -> None:
                try:
                    together[name] = run_for(b["all_duration_sec"], f)
                except EngineError as e:
                    errors.append(f"{name}: {e}")

            threads = [threading.Thread(target=work, args=item) for item in calls.items()]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        finally:
            for engine in (asr, llm, tts):
                engine.close()
    if errors:
        raise EngineError("、".join(errors))
    rows = []
    for k in calls:
        a, t = summarize(alone[k]), summarize(together[k])
        rows.append([k, a["median"], a["p90"], t["median"], t["p90"], f"{t['median'] / a['median']:.2f}倍"])
    print(f"\n3つ同時 {config['asr']['model']} + {config['llm']['model']} + {voice} {args.label}")
    print(table(["", "単体 中央値(秒)", "単体 9割(秒)", "同時 中央値(秒)", "同時 9割(秒)", "遅くなり方"], rows))
    print(f"VRAM：始める前 {before.used_mib / 1024:.1f} GB → 載せた後 {loaded / 1024:.1f} GB → 最大 "
          f"{vram.peak_mib / 1024:.1f} GB / 全体 {before.total_mib / 1024:.1f} GB")
    print("保存:", save(config, "all", {"label": args.label, "voice": voice, "alone": alone, "together": together,
                                       "vram_mib": {"before": before.used_mib, "loaded": loaded, "peak": vram.peak_mib,
                                                    "total": before.total_mib}}))


def run(config: Config, args: Namespace) -> int:
    {"asr": bench_asr, "llm": bench_llm, "tts": bench_tts, "all": bench_all}[args.kind](config, args)
    return 0
