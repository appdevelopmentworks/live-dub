"use client";

import { useState } from "react";
import { type ExportedVoice, exportVoice, reason } from "../lib/engine";
import { duration } from "../lib/time";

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
      setFailure(reason(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="voice" aria-label="読み上げの音声">
      {done ? (
        <p role="status">
          <strong>1本の WAV に書き出しました（{duration(done.sec)}）</strong>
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
