"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { type Rating, type RatingResult, fetchRating, rate, reason } from "../../lib/engine";

const MEANING: [number, string][] = [
  [5, "そのまま通訳として使える"], [4, "少し不自然だが、意味は正しい"], [3, "意味は分かるが、抜けや誤りがある"],
  [2, "意味が違う部分が多い"], [1, "使えない"],
];

const kind = (r: RatingResult) =>
  `${r.own ? "この回の訳" : "訳し直し"}（${r.mode === "summary" ? "要約" : "通常"}）${r.own ? "" : `・${r.model}・think ${r.think}`}`;

/** 訳の評価（M5）。どの設定の訳かは、点を付け終わるまで見せない */
export function RatingPanel({ port, session }: { port: number; session: number }) {
  const [rating, setRating] = useState<Rating | null>(null);
  const [at, setAt] = useState<number | null>(null);
  const [failure, setFailure] = useState("");
  const saving = useRef(false);
  useEffect(() => {
    fetchRating(port, session).then(setRating, (e: unknown) => setFailure(reason(e)));
  }, [port, session]);

  const item = at === null ? undefined : rating?.items[at];
  const give = useCallback(async (score: number) => {
    if (!item || at === null || saving.current) return;
    saving.current = true;
    setFailure("");
    try {
      const next = await rate(port, session, item, score);
      setRating(next);
      // 付け直したときも、次のまだ付けていない訳へ進む。全部付いたら結果を出す
      const rest = [...next.items.keys()].filter((i) => next.items[i]?.score === null);
      setAt(rest.find((i) => i > at) ?? rest[0] ?? null);
    } catch (e) {
      setFailure(reason(e));
    } finally {
      saving.current = false;
    }
  }, [at, item, port, session]);
  useEffect(() => {
    if (!item) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.repeat || e.ctrlKey || e.altKey || e.metaKey || !/^[1-5]$/.test(e.key)) return;
      e.preventDefault();
      void give(Number(e.key));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [give, item]);

  if (!rating) return failure ? <p className="message fail" role="alert">{failure}</p> : <p className="message" role="status">読み込んでいます…</p>;
  const total = rating.items.length;
  const done = rating.items.filter((i) => i.score !== null).length;
  if (total === 0) return <p className="message">訳した文がないので、評価できません</p>;

  if (item && at !== null) {
    return (
      <div className="judge">
        <p className="detail">{at + 1} / {total}（キーボードの 1〜5 でも付けられます）</p>
        <p lang="en" className="en">{item.en}</p>
        <p className="ja" aria-live="polite">{item.ja}</p>
        <div className="scores">
          {MEANING.map(([score, meaning]) => (
            <button key={score} type="button" aria-pressed={item.score === score} onClick={() => void give(score)}><strong>{score}</strong>{meaning}</button>
          ))}
        </div>
        <div className="row">
          <button type="button" disabled={at === 0} onClick={() => setAt(at - 1)}>前の訳</button>
          <button type="button" disabled={at === total - 1} onClick={() => setAt(at + 1)}>次の訳</button>
          <button type="button" onClick={() => setAt(null)}>ここまでにする</button>
        </div>
        {failure && <p className="message fail" role="alert">{failure}</p>}
      </div>
    );
  }
  const unrated = rating.items.findIndex((i) => i.score === null);
  return (
    <>
      <p className="detail">選んだ文の訳 {total} 個のうち、{done} 個に点を付けました。目安は平均 {rating.goal} 以上です。</p>
      {rating.results.length > 0 && (
        <table className="plain">
          <thead><tr><th scope="col">訳</th><th scope="col">平均</th><th scope="col">数</th>{[1, 2, 3, 4, 5].map((n) => <th key={n} scope="col">{n}点</th>)}</tr></thead>
          <tbody>
            {rating.results.map((r) => (
              <tr key={kind(r)}><th scope="row">{kind(r)}</th><td><strong>{r.mean.toFixed(2)}</strong></td><td>{r.count}</td>{r.scores.map((n, i) => <td key={i}>{n}</td>)}</tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="row">
        <button type="button" className={unrated >= 0 ? "primary" : ""} onClick={() => setAt(Math.max(0, unrated))}>
          {done === 0 ? "評価を始める" : unrated >= 0 ? "続きから評価する" : "付けた点を見直す"}
        </button>
      </div>
      <p className="detail">
        別の設定の訳と比べるには、engine フォルダーで <code>uv run livedub-engine retranslate --session {session}</code> を実行してから、この画面を開き直してください。
      </p>
    </>
  );
}
