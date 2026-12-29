"use client";

import { useState } from "react";
import { type ExportedVoice, exportVoice } from "../lib/engine";

function length(sec: number): string {
  const s = Math.round(sec);
  return s < 60 ? `${s}秒` : `${Math.floor(s / 60)}分${s % 60}秒`;
}

/** 停止した後に出す。保存した読み上げを、1本の WAV にする。 */
export function VoicePanel({ port, session, count }: { port: number; session: number; count: number }) {
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<ExportedVoice | null>(null);
  const [failure, setFailure] = useState("");

  const run = async () => {
    setBusy(true);
    setFailure("");
    try {
      setDone(await exportVoice(port, session));
    } catch (e) {
      setFailure(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="voice" aria-label="読み上げの音声">
      {done ? (
        <p role="status">
          <strong>1本の WAV に書き出しました（{length(done.sec)}）</strong>
          <span className="path">{done.path}</span>
          {done.missing > 0 && <span className="status warn">音声を保存できなかった {done.missing} 文は、無音になっています</span>}
        </p>
      ) : (
        <>
          <p>読み上げの音声を {count} 文、保存しました</p>
          <button type="button" disabled={busy} onClick={() => void run()}>{busy ? "書き出しています…" : "1本の WAV に書き出す"}</button>
        </>
      )}
      {failure && <p className="status fail" role="alert">{failure}</p>}
    </section>
  );
}
