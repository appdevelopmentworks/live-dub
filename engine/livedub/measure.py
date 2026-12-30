"""測定画面の中身：遅れの集計、時刻の書き出し、訳の評価（M5）、読む速さの評価（M6）。docs/measurement.md。"""

from __future__ import annotations

import csv
import io
import json
import random
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .bench import SENTENCES_JA, read_sentences
from .config import Config
from .engines.base import EngineError, LlmEngine
from .exports import ExportError, session_file, write
from .history import find_session
from .pipeline.lag import lag_sec, summarize
from .pipeline.translate import budget_chars, build_messages, clean_output
from .store import Store

Row = dict[str, Any]
TRANSLATED = ("full", "summary")
OWN = 0  # 訳の番号のうち、セッションを動かしたときの訳を表すもの
HEARD = ("ok", "partly", "no")  # ○ △ ×


# ---- 遅れ（M1）


def view(config: Config, store: Store, session_id: int) -> dict[str, Any]:
    find_session(store, session_id)
    rows = [r for r in store.utterances(session_id) if r["mode"] != "filler"]
    spoken = [r for r in rows if r["play_start_ms"] is not None]
    # 1倍の速さに直した、1秒あたりの字数。llm.ja_chars_per_sec と比べる
    sec = sum(r["audio_sec"] * r["speed"] for r in spoken)
    return summarize(rows) | {
        "points": [{"id": r["id"], "at_sec": r["src_end_ms"] / 1000, "lag_sec": lag_sec(r), "en": r["src_text"], "ja": r["ja_text"]}
                   for r in spoken],
        "chars_per_sec": sum(len(r["ja_text"]) for r in spoken) / sec if sec else None,
        "assumed_chars_per_sec": config["llm"]["ja_chars_per_sec"],
        "goals": {k: v for k, v in config["measure"].items() if k.startswith("goal_")}}


def export_times(config: Config, store: Store, session_id: int) -> Path:
    """文ごとの全時刻（セッション開始からのミリ秒）。Excel でそのまま開けるように、BOM を付ける。"""
    session, rows = find_session(store, session_id), store.utterances(session_id)
    if not rows:
        raise ExportError("このセッションには、書き出す文がありません")
    out = io.StringIO(newline="")
    w = csv.DictWriter(out, [*rows[0], "lag_sec"])
    w.writeheader()
    w.writerows(r | {"lag_sec": lag_sec(r)} for r in rows)
    return write(session_file(config, session, ".times.csv"), out.getvalue().encode("utf-8-sig"))


# ---- 訳の評価（M5）


def _sample(config: Config, store: Store, session_id: int) -> list[Row]:
    """評価する文。同じセッションなら、いつも同じ文を選ぶ（訳し直しと比べるため）。"""
    rows = [r for r in store.utterances(session_id) if r["mode"] in TRANSLATED]
    count = min(len(rows), config["measure"]["rating_sentences"])
    return sorted(random.Random(session_id).sample(rows, count), key=lambda r: r["id"])


def rating(config: Config, store: Store, session_id: int) -> dict[str, Any]:
    """items は評価するもの。どの設定の訳かは入れず、並びも混ぜる（知っていると点が引っぱられるため）。

    同じ文で言葉まで同じ訳は1つにまとめ、点は全部に付ける。
    """
    used = json.loads(find_session(store, session_id)["settings_json"])["llm"]
    scores, redone = store.ratings(session_id), {}
    for t in store.translations(session_id):
        redone.setdefault(t["utterance_id"], []).append(t)
    items, kinds = [], {}
    for r in _sample(config, store, session_id):
        own = {"id": OWN, "model": used["model"], "think": str(used["think"]).lower(), "mode": r["mode"], "ja_text": r["ja_text"]}
        same: dict[str, list[Row]] = {}
        for t in [own, *redone.get(r["id"], [])]:
            same.setdefault(t["ja_text"], []).append(t)
        found = []
        for ja, group in same.items():
            score = next((s for t in group if (s := scores.get((r["id"], t["id"])))), None)
            found.append({"utterance_id": r["id"], "en": r["src_text"], "ja": ja, "translations": [t["id"] for t in group], "score": score})
            for t in group if score else []:
                kinds.setdefault((t["id"] != OWN, t["model"], t["think"], t["mode"]), []).append(score)
        random.Random(r["id"]).shuffle(found)
        items += found
    results = [{"own": not again, "model": model, "think": think, "mode": mode, "count": len(s), "mean": sum(s) / len(s),
                "scores": [s.count(n) for n in range(1, 6)]} for (again, model, think, mode), s in sorted(kinds.items())]
    return {"items": items, "results": results, "goal": config["measure"]["goal_rating"]}


def rate(config: Config, store: Store, session_id: int, utterance_id: int, translations: Sequence[int], score: int) -> None:
    if not 1 <= score <= 5:
        raise ExportError("点は 1〜5 で付けてください")
    known = {(i["utterance_id"], t) for i in rating(config, store, session_id)["items"] for t in i["translations"]}
    if not translations or any((utterance_id, t) not in known for t in translations):
        raise ExportError("評価する訳が見つかりません。画面を開き直してください")
    store.rate(utterance_id, translations, score)


def retranslate(config: Config, store: Store, session_id: int, llm: LlmEngine, think: str, modes: Sequence[str]) -> tuple[int, list[str]]:
    """評価する文を、いまの設定で訳し直して残す。(残した数, 訳せなかった理由)。

    直前の流れには、動かしたときの訳を使う（どの設定でも同じ条件にするため）。
    """
    cfg, before = config["llm"], [r for r in store.utterances(session_id) if r["mode"] != "filler" and r["ja_text"]]
    done, failed = 0, []
    for r in _sample(config, store, session_id):
        pairs = [(b["src_text"], b["ja_text"]) for b in before if b["id"] < r["id"]]
        for mode in modes:
            summary = mode == "summary"
            budget = budget_chars((r["src_end_ms"] - r["src_start_ms"]) / 1000, config["tts"]["base_speed"], cfg, summary)
            try:
                ja = clean_output(llm.generate(build_messages(r["src_text"], budget, cfg, pairs=pairs, summary=summary,
                                                              glossary=config.data.get("glossary", []))).text)
            except EngineError as e:
                failed.append(str(e))
                continue
            if not ja:
                failed.append("訳が空でした")
                continue
            store.save_translation(r["id"], cfg["model"], think, mode, ja)
            done += 1
    return done, failed


# ---- 読む速さの評価（M6）


def listen_sentence(config: Config, index: int, speed: float) -> str:
    sentences = read_sentences(SENTENCES_JA)[:config["measure"]["listen_sentences"]]
    if not 0 <= index < len(sentences) or speed not in config["measure"]["listen_speeds"]:
        raise ExportError("聞く文が見つかりません。画面を開き直してください")
    return sentences[index]


def listening(config: Config, store: Store, voice: tuple[str, str]) -> dict[str, Any]:
    """速いほうから順に聞く。本番ではどの文も初めて聞くので、速い回を、文を知らないうちに済ませる。"""
    m, heard, items = config["measure"], store.heard(*voice), []
    sentences = read_sentences(SENTENCES_JA)[:m["listen_sentences"]]
    speeds = sorted(m["listen_speeds"], reverse=True)
    for speed in speeds:
        order = list(range(len(sentences)))
        random.Random(speed).shuffle(order)
        items += [{"index": i, "speed": speed, "text": sentences[i], "result": heard.get((speed, sentences[i]))} for i in order]
    results = [{"speed": s} | {h: sum(i["speed"] == s and i["result"] == h for i in items) for h in HEARD} for s in speeds]
    return {"voice": f"{voice[0]}（{voice[1]}）", "items": items, "results": [r for r in results if any(r[h] for h in HEARD)]}


def heard(config: Config, store: Store, voice: tuple[str, str], index: int, speed: float, result: str) -> None:
    if result not in HEARD:
        raise ExportError("○、△、× のどれかで答えてください")
    store.save_heard(*voice, speed, listen_sentence(config, index, speed), result)


def forget_heard(store: Store, voice: tuple[str, str]) -> None:
    store.delete_heard(*voice)
