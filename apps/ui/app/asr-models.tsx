"use client";

import { useEffect, useState } from "react";
import { type AsrModels, type Download, cancelDownload, downloadModel, fetchAsrModels, reason } from "../lib/engine";
import { percent } from "./voice-controls";

const POLL_MS = 1000;
const NOTE: Record<string, string> = {
  "large-v3": "初期値です。",
  "large-v3-turbo": "文字起こしが速く、メモリも少なめです。無音の所で勝手に作った文を、捨てにくくなります。",
};
const gb = (bytes: number) => (bytes / 1e9).toFixed(2);

export function Progress({ download }: { download: Download }) {
  const ratio = download.total ? Math.min(1, download.done / download.total) : 0;
  return (
    <p className="progress">
      <span>{download.name} をダウンロードしています… {percent(ratio)}（{gb(download.done)} / {gb(download.total)} GB）</span>
      <progress value={ratio} aria-label="ダウンロードの進み具合" />
    </p>
  );
}

/** 文字起こしのモデルを選ぶ。ないものは、ここで「ダウンロード」を押したときだけ取りに行く */
export function AsrModelPicker({ port, current, onChoose }: { port: number; current: string; onChoose: (name: string) => Promise<boolean> }) {
  const [found, setFound] = useState<AsrModels | null>(null);
  const [failure, setFailure] = useState("");
  const running = found?.download?.status === "running";
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const look = () =>
      fetchAsrModels(port).then((f) => {
        if (!active) return;
        setFound(f);
        if (f.download?.status === "running") timer = setTimeout(look, POLL_MS);
      }, (e: unknown) => active && setFailure(reason(e)));
    void look();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [port, running]);
  useEffect(() => {
    if (location.hash === "#asr") document.getElementById("asr")?.scrollIntoView();
  }, [found !== null]);

  const act = async (action: Promise<AsrModels>) => {
    setFailure("");
    try {
      setFound(await action);
    } catch (e) {
      setFailure(reason(e));
    }
  };
  if (!found) return failure ? <p className="status fail" role="alert">{failure}</p> : null;
  const { download } = found;
  return (
    <fieldset className="models">
      <legend>モデル</legend>
      {found.models.map((m) => (
        <div key={m.name}>
          <label className="check">
            <input type="radio" name="asr-model" checked={m.name === current} disabled={!m.installed || m.size_gb === null} onChange={() => void onChoose(m.name)} />
            {m.name}
          </label>
          <span className="detail">
            {NOTE[m.name]}{m.vram_gb !== null && `GPU のメモリを約 ${m.vram_gb} GB 使います。`}{!m.installed && "まだ入っていません。"}
          </span>
          {!m.installed && m.size_gb !== null && !(running && download?.name === m.name) && (
            <button type="button" className={m.name === current ? "primary" : ""} disabled={running} onClick={() => void act(downloadModel(port, m.name))}>
              ダウンロード（約 {m.size_gb} GB）
            </button>
          )}
          {running && download?.name === m.name && <button type="button" onClick={() => void act(cancelDownload(port))}>やめる</button>}
        </div>
      ))}
      {running && download && <Progress download={download} />}
      {download?.status === "failed" && <p className="status fail" role="alert">{download.message}</p>}
      {failure && <p className="status fail" role="alert">{failure}</p>}
      <p className="detail">ダウンロードは Hugging Face（huggingface.co）から行います。押したときだけつなぎます。途中でやめると、次ははじめから取り直します。</p>
    </fieldset>
  );
}
