"use client";

import Link from "next/link";
import { type FormEvent, useEffect, useReducer, useRef, useState } from "react";
import { type EngineState, post, watchEngine, watchEvents } from "../lib/engine";
import { EMPTY, reduce } from "../lib/subtitles";

const FILE_KEY = "livedub.file";

function clock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

export default function MainPage() {
  const [engine, setEngine] = useState<EngineState>({ status: "starting" });
  const [view, dispatch] = useReducer(reduce, EMPTY);
  const [file, setFile] = useState("");
  const [paused, setPaused] = useState(false);
  const [failure, setFailure] = useState("");
  const [follow, setFollow] = useState(true);
  const list = useRef<HTMLDivElement>(null);
  const port = engine.status === "ready" ? engine.port : null;

  useEffect(() => setFile(localStorage.getItem(FILE_KEY) ?? ""), []);
  useEffect(() => watchEngine(setEngine), []);
  useEffect(() => (port === null ? undefined : watchEvents(port, dispatch)), [port]);
  useEffect(() => {
    if (view.session !== "running") setPaused(false);
  }, [view.session]);
  useEffect(() => {
    if (follow && list.current) list.current.scrollTop = list.current.scrollHeight;
  }, [view.lines, view.partial, follow]);

  const send = async (path: string, body?: unknown): Promise<boolean> => {
    if (port === null) return false;
    setFailure("");
    try {
      await post(port, path, body);
      return true;
    } catch (e) {
      setFailure(e instanceof Error ? e.message : String(e));
      return false;
    }
  };
  const start = (e: FormEvent) => {
    e.preventDefault();
    localStorage.setItem(FILE_KEY, file);
    setFollow(true);
    void send("session/start", { file });
  };
  const togglePause = async () => {
    if (await send(paused ? "speak/resume" : "speak/pause")) setPaused(!paused);
  };

  const idle = view.session === "stopped";
  const lagLevel = view.lagSec === null ? "" : view.lagSec > 8 ? "fail" : view.lagSec > 4 ? "warn" : "ok";
  const problems = [
    engine.status === "stopped" ? engine.message : "", failure, view.error, view.down.llm ?? "", view.down.tts ?? "",
  ].filter(Boolean);

  return (
    <main className="player">
      <header>
        <h1>LiveDub</h1>
        <Link href="/check" className="link">疎通確認</Link>
      </header>
      <form className="controls" onSubmit={start}>
        <label>
          <span>音声・動画ファイルの場所</span>
          <input value={file} onChange={(e) => setFile(e.target.value)} disabled={!idle} spellCheck={false}
            placeholder="C:\Dev\live-dub\samples\lecture01.wav" />
        </label>
        {idle ? (
          <button type="submit" className="primary" disabled={port === null || !file.trim()}>開始</button>
        ) : (
          <button type="button" onClick={() => void send("session/stop")}>停止</button>
        )}
        <button type="button" disabled={view.session !== "running"} aria-pressed={paused} onClick={() => void togglePause()}>
          {paused ? "読み上げを再開" : "読み上げを一時停止"}
        </button>
      </form>
      <dl className="numbers">
        <div><dt>状態</dt><dd>{port === null ? "起動中" : { stopped: "停止中", preparing: "準備中", running: "実行中" }[view.session]}</dd></div>
        <div><dt>遅れ</dt><dd className={lagLevel}>{view.lagSec === null ? "–" : `${view.lagSec.toFixed(1)} 秒`}</dd></div>
        <div><dt>たまり</dt><dd>{view.backlogSec === null ? "–" : `${view.backlogSec.toFixed(1)} 秒`}</dd></div>
        <div><dt>速さ</dt><dd>{view.speed === null ? "–" : `${view.speed.toFixed(2)} 倍`}</dd></div>
      </dl>
      {problems.map((p) => <p key={p} className="message fail" role="alert">{p}</p>)}
      <div className="history" ref={list} tabIndex={0} aria-label="字幕の履歴"
        onScroll={(e) => {
          const el = e.currentTarget;
          setFollow(el.scrollHeight - el.scrollTop - el.clientHeight < 40);
        }}>
        {view.lines.length === 0 && !view.partial && (
          <p className="empty">{view.session === "preparing" ? "モデルを準備しています。はじめは30秒ほどかかります" : "開始すると、ここに字幕が出ます"}</p>
        )}
        {view.lines.map((l) => (
          <article key={l.id} className={l.speaking ? "line speaking" : "line"}>
            <time>{clock(l.startMs)}</time>
            <div>
              <p lang="en" className="en">{l.en}</p>
              <p className="ja">{l.ja}{l.mark && <span className="mark">{l.mark}</span>}</p>
            </div>
          </article>
        ))}
        {view.partial && <article className="line"><time /><p lang="en" className="en partial">{view.partial}</p></article>}
      </div>
      {!follow && <button type="button" className="latest" onClick={() => setFollow(true)}>最新へ</button>}
    </main>
  );
}
