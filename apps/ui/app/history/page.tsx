"use client";

import { useCallback, useEffect, useState } from "react";
import {
  type EngineState, type PastLine, type PastSession, type SubtitleFormat,
  deleteSession, exportSubtitles, exportVoice, fetchLines, fetchSessions, reason, watchEngine,
} from "../../lib/engine";
import { clock } from "../../lib/time";
import { SessionHead, SessionList } from "../session-list";
import { TopBar } from "../top-bar";

const FORMATS: [SubtitleFormat, string][] = [
  ["srt-ja", "SRT（日本語）"], ["srt-en", "SRT（英語）"], ["srt-both", "SRT（両方）"], ["md", "Markdown"],
];
const MARK: Record<string, string> = { summary: "要約", skipped: "省略", untranslated: "訳せませんでした", unspoken: "読み上げなし" };

function Detail({ port, session, onBack, onDeleted }: {
  port: number; session: PastSession; onBack: () => void; onDeleted: () => void;
}) {
  const [lines, setLines] = useState<PastLine[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const [message, setMessage] = useState("");
  const [failure, setFailure] = useState("");
  useEffect(() => {
    fetchLines(port, session.id).then(setLines, (e: unknown) => setFailure(reason(e)));
  }, [port, session.id]);

  const run = async (action: () => Promise<string | null>) => {
    setBusy(true);
    setMessage("");
    setFailure("");
    try {
      const done = await action();
      if (done !== null) setMessage(done);
    } catch (e) {
      setFailure(reason(e));
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    await deleteSession(port, session.id);
    onDeleted();
    return null;
  };

  return (
    <>
      <SessionHead session={session} onBack={onBack} />
      <div className="row" role="group" aria-label="書き出す">
        <span className="label">書き出す</span>
        {FORMATS.map(([format, label]) => (
          <button key={format} type="button" disabled={busy || !lines?.length}
            onClick={() => void run(async () => `書き出しました：${(await exportSubtitles(port, session.id, format)).path}`)}>{label}</button>
        ))}
        {session.voices > 0 && (
          <button type="button" disabled={busy}
            onClick={() => void run(async () => `書き出しました：${(await exportVoice(port, session.id)).path}`)}>1本の WAV</button>
        )}
        {!asking && <button type="button" className="danger" disabled={busy} onClick={() => setAsking(true)}>消す…</button>}
      </div>
      {asking && (
        <div className="need" role="alertdialog" aria-label="消す前の確認">
          <p>この字幕と時刻の記録{session.voices > 0 && `、文ごとの音声 ${session.voices} 個`}を消します。元に戻せません。書き出したファイルは残ります。</p>
          <button type="button" className="danger" disabled={busy} onClick={() => void run(remove)}>消す</button>
          <button type="button" autoFocus onClick={() => setAsking(false)}>やめる</button>
        </div>
      )}
      {message && <p className="path" role="status">{message}</p>}
      {failure && <p className="status fail" role="alert">{failure}</p>}
      <div className="history" tabIndex={0} aria-label="字幕の全文">
        {lines?.length === 0 && <p className="empty">字幕はありません</p>}
        {lines?.map((l) => (
          <article key={l.id} className="line">
            <time>{clock(l.start_ms)}</time>
            <div>
              <p lang="en" className="en">{l.en}</p>
              {l.mode !== "filler" && <p className="ja">{l.ja}{MARK[l.mode] && <span className="mark">{MARK[l.mode]}</span>}</p>}
            </div>
          </article>
        ))}
      </div>
    </>
  );
}

export default function HistoryPage() {
  const [engine, setEngine] = useState<EngineState>({ status: "starting" });
  const [sessions, setSessions] = useState<PastSession[] | null>(null);
  const [open, setOpen] = useState<PastSession | null>(null);
  const [failure, setFailure] = useState("");
  const port = engine.status === "ready" ? engine.port : null;

  useEffect(() => watchEngine(setEngine), []);
  const load = useCallback(() => {
    if (port !== null) fetchSessions(port).then(setSessions, (e: unknown) => setFailure(reason(e)));
  }, [port]);
  useEffect(load, [load]);

  if (port !== null && open) {
    return (
      <><TopBar here="/history" /><main className="player past">
        <Detail port={port} session={open} onBack={() => setOpen(null)} onDeleted={() => {
          setOpen(null);
          load();
        }} />
      </main></>
    );
  }
  return (
    <><TopBar here="/history" /><main className="past">
      <h1>履歴</h1>
      {engine.status === "stopped" && <p className="message fail" role="alert">{engine.message}</p>}
      {failure && <p className="message fail" role="alert">{failure}</p>}
      {!sessions && !failure && engine.status !== "stopped" && <p className="message" role="status">読み込んでいます…</p>}
      {sessions && <SessionList sessions={sessions} onOpen={setOpen} />}
    </main></>
  );
}
