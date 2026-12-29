"""1セッションの M1（docs/measurement.md）を文字で出す。測定画面（段階4）ができるまでの代わり。"""

from __future__ import annotations

from collections import Counter

from .bench import table
from .engines.base import EngineError
from .pipeline.lag import summarize
from .store import Store

MODES = {"full": "通常", "summary": "要約", "skipped": "省略", "filler": "相づち", "untranslated": "訳せず",
         "unspoken": "読めず"}
LEVELS = {0: "ふつう", 1: "速める", 2: "縮める", 3: "飛ばす"}


def report(store: Store, session_id: int | None = None) -> str:
    session = store.session(session_id)
    if session is None:
        raise EngineError("セッションの記録がありません" if session_id is None else f"セッション {session_id} はありません")
    segments, rows = store.segments(session["id"]), store.utterances(session["id"])
    s = summarize([r for r in rows if r["mode"] != "filler"])
    out = [f"セッション {session['id']}  {session['started_at']}  {session['source_name']}  {session['note'] or ''}".rstrip(),
           f"文 {len(rows)}（" + "、".join(f"{MODES[m]} {n}" for m, n in Counter(r["mode"] for r in rows).items()) + "）",
           f"区切り {len(segments)}（" + "、".join(f"{k} {n}" for k, n in Counter(x["cut_reason"] for x in segments).items())
           + f"）、捨てた {sum(x['dropped'] for x in segments)}"]
    out += [f"  捨てた文（{x['drop_reason']}）: {x['text']}" for x in segments if x["dropped"]]
    if not s["lag"]:
        return "\n".join([*out, "読み上げた文がないので、遅れは出せません"])
    lag, start = s["lag"], s["from_start"]
    out += [f"遅れ：中央値 {lag['median']:.2f} 秒、9割 {lag['p90']:.2f} 秒、最大 {lag['max']:.2f} 秒",
            f"話し始めから声が出るまで：中央値 {start['median']:.2f} 秒、9割 {start['p90']:.2f} 秒、最大 {start['max']:.2f} 秒",
            f"最初の5分 {s['first']:.2f} 秒 → 最後の5分 {s['last']:.2f} 秒（差 {s['last'] - s['first']:+.2f} 秒）"
            + ("  ※10分より短いので重なりあり" if s["edges_overlap"] else ""),
            "段階：" + "、".join(f"{LEVELS[k]} {v:.0%}" for k, v in s["levels"].items()), "",
            table(["区間", "平均(秒)", "9割(秒)"], [[k, v["mean"], v["p90"]] for k, v in s["sections"].items()])]
    return "\n".join(out)
