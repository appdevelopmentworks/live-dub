"use client";

import { useEffect, useState } from "react";
import { type Heard, type Listening, clearListening, fetchListening, playListening, reason, saveHeard } from "../../lib/engine";
import { times } from "../voice-controls";

const ANSWERS: [Heard, string, string][] = [["ok", "○", "聞き取れた"], ["partly", "△", "一部だけ聞き取れた"], ["no", "×", "聞き取れなかった"]];

/** 読む速さの評価（M6）。文と速さは、答えるまで見せない */
export function ListeningPanel({ port, onBack }: { port: number; onBack: () => void }) {
  const [listening, setListening] = useState<Listening | null>(null);
  const [at, setAt] = useState<number | null>(null);
  const [step, setStep] = useState<"playing" | "asking" | "answered">("asking");
  const [asking, setAsking] = useState(false);
  const [failure, setFailure] = useState("");
  const load = () => {
    setFailure("");
    fetchListening(port).then(setListening, (e: unknown) => setFailure(reason(e)));
  };
  useEffect(load, [port]);

  const item = at === null ? undefined : listening?.items[at];
  const play = async (i: number) => {
    const next = listening?.items[i];
    if (!next) return;
    setAt(i);
    setStep("playing");
    setFailure("");
    try {
      await playListening(port, next);
      setStep("asking");
    } catch (e) {
      setFailure(reason(e));
      setAt(null);
    }
  };
  const answer = async (result: Heard) => {
    if (!item) return;
    setFailure("");
    try {
      setListening(await saveHeard(port, item, result));
      setStep("answered");
    } catch (e) {
      setFailure(reason(e));
    }
  };
  const restart = async () => {
    setAsking(false);
    try {
      setListening(await clearListening(port));
    } catch (e) {
      setFailure(reason(e));
    }
  };

  const total = listening?.items.length ?? 0;
  const next = listening ? listening.items.findIndex((i) => i.result === null) : -1;
  return (
    <>
      <div className="head">
        <h1>読む速さの評価</h1>
        <button type="button" disabled={item !== undefined && step === "playing"} onClick={onBack}>測定に戻る</button>
      </div>
      {failure && <p className="message fail" role="alert">{failure}{!listening && <> <button type="button" onClick={load}>もう一度試す</button></>}</p>}
      {!listening && !failure && <p className="message" role="status">読み込んでいます…</p>}
      {listening && item && at !== null && (
        <div className="judge">
          <p className="detail">{at + 1} / {total}</p>
          <p className="ja" aria-live="polite">
            {step === "playing" ? "読んでいます…" : step === "asking" ? "聞き取れましたか" : item.text}
          </p>
          {step === "answered" && <p className="detail">{times(item.speed)}・{ANSWERS.find(([r]) => r === item.result)?.[2]}</p>}
          <div className="row">
            {step !== "answered" && ANSWERS.map(([result, mark, meaning]) => (
              <button key={result} type="button" disabled={step === "playing"} onClick={() => void answer(result)}><strong>{mark}</strong> {meaning}</button>
            ))}
            {step === "asking" && <button type="button" onClick={() => void play(at)}>聞き直す</button>}
            {step === "answered" && next >= 0 && <button type="button" className="primary" onClick={() => void play(next)}>次を聞く</button>}
            {step !== "playing" && <button type="button" onClick={() => setAt(null)}>{next < 0 ? "結果を見る" : "ここまでにする"}</button>}
          </div>
        </div>
      )}
      {listening && !item && (
        <>
          <p>同じ文を、速いほうから順に違う速さで聞きます。本番と同じように、1回聞いて答えてください。文と速さは、答えたあとに出ます。</p>
          <p className="detail">声：{listening.voice}・全部で {total} 回</p>
          {listening.results.length > 0 && (
            <table className="plain">
              <thead><tr><th scope="col">速さ</th>{ANSWERS.map(([r, mark, meaning]) => <th key={r} scope="col">{mark} {meaning}</th>)}</tr></thead>
              <tbody>{listening.results.map((r) => <tr key={r.speed}><th scope="row">{times(r.speed)}</th><td>{r.ok}</td><td>{r.partly}</td><td>{r.no}</td></tr>)}</tbody>
            </table>
          )}
          <div className="row">
            {next >= 0 && <button type="button" className="primary" onClick={() => void play(next)}>{listening.results.length ? "続きを聞く" : "始める"}</button>}
            {listening.results.length > 0 && !asking && <button type="button" onClick={() => setAsking(true)}>はじめからやり直す…</button>}
          </div>
          {asking && (
            <div className="need" role="alertdialog" aria-label="やり直す前の確認">
              <p>この声で答えた結果を消します。元に戻せません。</p>
              <button type="button" className="danger" onClick={() => void restart()}>消してやり直す</button>
              <button type="button" autoFocus onClick={() => setAsking(false)}>やめる</button>
            </div>
          )}
        </>
      )}
    </>
  );
}
