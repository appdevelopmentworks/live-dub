"""疎通確認。CLI の check と /api/check の両方から使う。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any

import httpx

from .config import Config
from .cuda_libs import CudaLibraryError, preload_cublas
from .engines import asr_engine, create_asr
from .engines.base import EngineError, EngineUnavailable, pick_style
from .engines.llm_ollama import OllamaLlm, choose_think
from .engines.tts_voicevox_compat import VoicevoxCompatTts


@dataclass(frozen=True)
class CheckItem:
    group: str
    name: str
    status: str  # ok | warn | fail
    detail: str
    fix: str = ""


def check_gpu(config: Config) -> list[CheckItem]:
    g = "GPU"
    if asr_engine(config["asr"]) == "mlx_whisper":
        from .gpu import gpu_info

        info = gpu_info()
        return [CheckItem(g, "機種", "ok", f"{info.name}（{info.driver}）、メモリの空き "
                          f"{(info.total_mib - info.used_mib) / 1024:.1f} / {info.total_mib / 1024:.1f} GB（GPU とアプリで分け合う）")]
    if config["asr"]["device"] != "cuda":
        return [CheckItem(g, "使い方", "warn", f"device = {config['asr']['device']}（GPU を使わない設定）")]
    import pynvml

    from .gpu import gpu_info

    try:
        info = gpu_info()
    except pynvml.NVMLError as e:
        return [CheckItem(g, "機種", "fail", f"NVIDIA の GPU が見つかりません: {e}", "NVIDIA のドライバを入れてください")]
    items = [CheckItem(g, "機種", "ok", f"{info.name}（ドライバ {info.driver}）、"
                       f"VRAM の空き {(info.total_mib - info.used_mib) / 1024:.1f} / {info.total_mib / 1024:.1f} GB")]
    try:
        items.append(CheckItem(g, "cuBLAS", "ok", str(preload_cublas() or "対象外（Windows 以外）")))
    except CudaLibraryError as e:
        return [*items, CheckItem(g, "cuBLAS", "fail", str(e), "engine フォルダで uv sync を実行してください")]
    import ctranslate2

    count, want = ctranslate2.get_cuda_device_count(), config["asr"]["compute_type"]
    types = ctranslate2.get_supported_compute_types("cuda") if count else set()
    ok = want in types
    items.append(CheckItem(g, "CTranslate2", "ok" if ok else "fail",
                           f"{ctranslate2.__version__}、GPU {count} 台、{want} は{'使える' if ok else '使えない'}",
                           "" if ok else "[asr] compute_type を変えるか、NVIDIA のドライバを新しくしてください"))
    return items


def describe_asr(asr: dict[str, Any]) -> str:
    return "mlx-whisper" if asr_engine(asr) == "mlx_whisper" else f"{asr['device']}・{asr['compute_type']}"


def check_asr(config: Config) -> list[CheckItem]:
    asr = config["asr"]
    engine = create_asr(config)
    try:
        engine.load()  # 読み込みのあと、無音1秒の文字起こしまで行う
    except EngineError as e:
        return [CheckItem("文字起こし", asr["model"], "fail", str(e), "モデルがなければ「設定」でダウンロードしてください。あるなら、GPU の欄を確かめてください")]
    finally:
        engine.close()
    return [CheckItem("文字起こし", asr["model"], "ok",
                      f"{describe_asr(asr)} で読み込みと試し実行ができた")]


def check_llm(config: Config, transport: httpx.BaseTransport | None = None) -> list[CheckItem]:
    g, llm = "翻訳", config["llm"]
    client = OllamaLlm({**llm, "first_token_timeout_sec": config["check"]["timeout_sec"]}, None, transport)
    items: list[CheckItem] = []
    try:
        items.append(CheckItem(g, "Ollama", "ok", f"版 {client.version()}"))
        client.require_local()
        if llm["model"] not in [m.name for m in client.models()]:
            return [*items, CheckItem(g, llm["model"], "fail", "モデルが入っていません", f"ollama pull {llm['model']}")]
        items.append(CheckItem(g, llm["model"], "ok", "モデルがある"))
        thinking = client.thinking()
    except EngineUnavailable as e:
        return [*items, CheckItem(g, "Ollama", "fail", str(e), "Ollama を起動してください")]
    except EngineError as e:
        return [*items, CheckItem(g, llm["model"], "fail", str(e), "設定で、別の翻訳モデルを選んでください")]
    finally:
        client.close()
    values = thinking.get("values", [])
    think = choose_think(llm["think"], values)
    detail = f"使える値 {values or 'なし'}、既定 {thinking.get('default', 'なし')}、送る値 {'送らない' if think is None else think}"
    if values and think not in values:
        items.append(CheckItem(g, "考える量", "warn", detail, "[llm] think をモデルが受け付ける値にしてください"))
    else:
        items.append(CheckItem(g, "考える量", "ok", detail))
    return items


def check_tts(config: Config, transport: httpx.BaseTransport | None = None) -> list[CheckItem]:
    g, tts = "読み上げ", config["tts"]
    client = VoicevoxCompatTts({**tts, "timeout_sec": config["check"]["timeout_sec"]}, transport)
    items: list[CheckItem] = []
    try:
        items.append(CheckItem(g, "AivisSpeech", "ok", f"版 {client.version()}"))
        styles = client.styles()
    except EngineError as e:
        return [*items, CheckItem(g, "AivisSpeech", "fail", str(e), "AivisSpeech を起動してください")]
    finally:
        client.close()
    try:
        s = pick_style(styles, tts["speaker_name"], tts["style_name"])
    except EngineError as e:
        return [*items, CheckItem(g, "話者", "fail", str(e), "[tts] speaker_name と style_name を確かめてください")]
    names = "、".join(f"{x.speaker_name}/{x.style_name}" for x in styles)
    return [*items, CheckItem(g, "話者", "ok", f"使う声 {s.speaker_name}/{s.style_name}（全部で {len(styles)}: {names}）")]


def run_checks(config: Config) -> list[CheckItem]:
    gpu = check_gpu(config)  # VRAM の空きは、文字起こしのモデルを載せる前に見る
    with ThreadPoolExecutor() as pool:
        rest = list(pool.map(lambda check: check(config), (check_asr, check_llm, check_tts)))
    return [*gpu, *(item for items in rest for item in items)]


def to_json(items: list[CheckItem]) -> dict[str, Any]:
    return {"ok": all(i.status != "fail" for i in items), "items": [asdict(i) for i in items]}


def to_text(items: list[CheckItem]) -> str:
    mark = {"ok": "[ OK ]", "warn": "[注意]", "fail": "[ NG ]"}
    lines = []
    for i in items:
        lines.append(f"{mark[i.status]} {i.group} / {i.name}: {i.detail}")
        if i.fix:
            lines.append(f"       直し方: {i.fix}")
    return "\n".join(lines)
