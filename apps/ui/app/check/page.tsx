"use client";

import { useEffect, useState } from "react";
import { type CheckResult, type EngineState, fetchCheck, watchEngine } from "../../lib/engine";
import { TopBar } from "../top-bar";

const LABEL = { ok: "OK", warn: "注意", fail: "NG" } as const;

export default function CheckPage() {
  const [engine, setEngine] = useState<EngineState>({ status: "starting" });
  const [result, setResult] = useState<CheckResult | null>(null);
  const [error, setError] = useState("");
  const [run, setRun] = useState(0);

  useEffect(() => watchEngine(setEngine), []);

  const port = engine.status === "ready" ? engine.port : null;
  useEffect(() => {
    if (port === null) return;
    const abort = new AbortController();
    setResult(null);
    setError("");
    fetchCheck(port, abort.signal)
      .then(setResult)
      .catch((e: unknown) => {
        if (!abort.signal.aborted) setError(`確かめられませんでした: ${String(e)}`);
      });
    return () => abort.abort();
  }, [port, run]);

  const checking = port !== null && result === null && error === "";
  const failed = engine.status === "stopped" || error !== "" || result?.ok === false;
  const message =
    engine.status === "starting" ? "engine を起動しています…"
    : engine.status === "stopped" ? engine.message
    : checking ? "確かめています…（文字起こしのモデルを読み込むので、少しかかります）"
    : error || (result?.ok ? "すべて使えます" : "使えないものがあります。直し方を見て、もう一度確かめてください");

  return (
    <><TopBar here="/check" /><main>
      <div className="head">
        <h1>疎通確認</h1>
        <button type="button" disabled={port === null || checking} onClick={() => setRun((n) => n + 1)}>
          もう一度確かめる
        </button>
      </div>
      <p className={failed ? "message fail" : "message"} role="status">{message}</p>
      {result && (
        <ul className="checks">
          {result.items.map((item) => (
            <li key={`${item.group}/${item.name}`}>
              <span className={`status ${item.status}`}>{LABEL[item.status]}</span>
              <div>
                <div>{item.group}：{item.name}</div>
                <div className="detail">{item.detail}</div>
                {item.fix && <div className="fix">直し方：{item.fix}</div>}
              </div>
            </li>
          ))}
        </ul>
      )}
    </main></>
  );
}
