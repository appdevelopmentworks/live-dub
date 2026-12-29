"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  type EngineState, type Models, type Settings, type SettingsView, type Trial,
  fetchModels, fetchSettings, pickFolder, reason, saveSettings, tryModel, watchEngine,
} from "../../lib/engine";
import { GlossaryPanel } from "../glossary-panel";

export default function SettingsPage() {
  const [engine, setEngine] = useState<EngineState>({ status: "starting" });
  const [settings, setSettings] = useState<SettingsView | null>(null);
  const [models, setModels] = useState<Models | null>(null);
  const [trial, setTrial] = useState<Trial | null>(null);
  const [trying, setTrying] = useState(false);
  const [failure, setFailure] = useState("");
  const port = engine.status === "ready" ? engine.port : null;

  useEffect(() => watchEngine(setEngine), []);
  const load = useCallback(async () => {
    if (port === null) return;
    setFailure("");
    try {
      setSettings(await fetchSettings(port));
      setModels(await fetchModels(port));
    } catch (e) {
      setFailure(reason(e));
    }
  }, [port]);
  useEffect(() => void load(), [load]);

  const save = async (values: Partial<Settings>) => {
    if (port === null) return;
    setFailure("");
    try {
      setSettings(await saveSettings(port, values));
      if ("llm.model" in values) setTrial(null);
    } catch (e) {
      setFailure(reason(e));
    }
  };
  const attempt = async () => {
    if (port === null) return;
    setTrying(true);
    setTrial(null);
    setFailure("");
    try {
      setTrial(await tryModel(port));
    } catch (e) {
      setFailure(reason(e));
    } finally {
      setTrying(false);
    }
  };

  const folder = settings ? settings["export.dir"] || settings.downloads_dir : "";
  const changeFolder = async () => {
    try {
      const chosen = await pickFolder(folder);
      if (chosen !== null) await save({ "export.dir": chosen });
    } catch (e) {
      setFailure(reason(e));
    }
  };

  const current = settings?.["llm.model"] ?? "";
  const installed = models?.models.some((m) => m.name === current) ?? false;
  return (
    <main className="settings">
      <header>
        <h1>設定</h1>
        <Link href="/" className="link">戻る</Link>
      </header>
      {engine.status === "starting" && <p className="message" role="status">engine を起動しています…</p>}
      {engine.status === "stopped" && <p className="message fail" role="alert">{engine.message}</p>}
      {failure && <p className="message fail" role="alert">{failure}</p>}

      <section>
        <h2>翻訳モデル</h2>
        <p className="detail">Ollama に入っているモデルから選びます。変えると、次に「開始」を押したときから使います。GPU のメモリに入りきらない大きさのモデルは、とても遅くなります。</p>
        {models?.models.length === 0 && (
          <p className="message">使えるモデルがまだありません。PowerShell で <code>ollama pull {current}</code> を実行すると入ります。終わったら「一覧を読み直す」を押してください。</p>
        )}
        <div className="row">
          <select aria-label="翻訳モデル" value={current} disabled={!models || trying}
            onChange={(e) => void save({ "llm.model": e.target.value })}>
            {current && !installed && <option value={current} disabled>{current}（入っていません）</option>}
            {models?.models.map((m) => <option key={m.name} value={m.name}>{m.name}（{m.size_gb} GB）</option>)}
          </select>
          <button type="button" className="primary" disabled={!installed || trying} onClick={() => void attempt()}>
            {trying ? "訳しています…" : "試しに訳す"}
          </button>
          <button type="button" disabled={port === null || trying} onClick={() => void load()}>一覧を読み直す</button>
        </div>
        {trying && <p className="message" role="status">モデルを読み込んで、3つの文を訳しています。はじめは1分以上かかることがあります</p>}
        {trial && (
          <ul aria-label={`${trial.model} の訳`}>
            {trial.results.map((r) => (
              <li key={r.en}>
                <span className={r.error ? "status fail" : "status"}>{r.sec.toFixed(1)} 秒</span>
                <div>
                  <p lang="en" className="detail">{r.en}</p>
                  <p className={r.error ? "status fail" : ""}>{r.error || r.ja}</p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      {port !== null && <GlossaryPanel port={port} />}

      <section>
        <h2>読み上げの音声</h2>
        <label className="check">
          <input type="checkbox" checked={settings?.["voice.save"] ?? false} disabled={!settings}
            onChange={(e) => void save({ "voice.save": e.target.checked })} />
          <span>読み上げの音声を保存する</span>
        </label>
        <p className="detail">次に「開始」を押したときから、読み上げた文を1つずつ WAV で保存します。停止すると、読み上げた時刻どおりに並べて1本の WAV に書き出せます。</p>
      </section>

      <section>
        <h2 id="export-dir">書き出し先</h2>
        <p className="detail">1本の WAV、字幕、用語集の CSV を、このフォルダーに作ります。</p>
        <div className="row">
          <p className="path" aria-labelledby="export-dir">{folder}</p>
          <button type="button" disabled={!settings} onClick={() => void changeFolder()}>変更…</button>
          {settings?.["export.dir"] && (
            <button type="button" onClick={() => void save({ "export.dir": "" })}>ダウンロードフォルダーに戻す</button>
          )}
        </div>
      </section>

      <section>
        <h2>起動</h2>
        <label className="check">
          <input type="checkbox" checked={settings?.["services.auto_start"] ?? false} disabled={!settings}
            onChange={(e) => void save({ "services.auto_start": e.target.checked })} />
          <span>LiveDub を開いたとき、Ollama と AivisSpeech が動いていなければ起動する</span>
        </label>
      </section>
    </main>
  );
}
