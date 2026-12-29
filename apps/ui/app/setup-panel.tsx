"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  type ServiceApp, type ServiceItem, type Services, fetchModels, fetchServices, openDownload, startService,
} from "../lib/engine";

type Phase = { state: "starting"; since: number } | { state: "missing" } | { state: "failed"; message: string };

/** 画面を行き来しても、同じアプリを何度も起動しないように、画面の外で覚えておく */
const phases = new Map<ServiceApp, Phase>();

const PURPOSE: Record<ServiceApp, string> = { ollama: "翻訳", aivis: "日本語の読み上げ" };

/** 翻訳と読み上げに要るアプリを確かめ、起動するか、入れ方を案内する。そろっていれば何も出さない。 */
export function SetupPanel({ port }: { port: number }) {
  const [services, setServices] = useState<Services | null>(null);
  const [model, setModel] = useState(""); // 選んであるのに入っていない翻訳モデル
  const [error, setError] = useState("");
  const [, redraw] = useState(0);

  const launch = useCallback(async (app: ServiceApp) => {
    phases.set(app, { state: "starting", since: Date.now() });
    redraw((n) => n + 1);
    try {
      if ((await startService(app)) === "missing") phases.set(app, { state: "missing" });
    } catch (e) {
      phases.set(app, { state: "failed", message: String(e) });
    }
    redraw((n) => n + 1);
  }, []);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const look = async () => {
      let next: Services;
      try {
        next = await fetchServices(port);
        setError("");
      } catch (e) {
        if (!active) return;
        setError(`アプリの状態を確かめられません: ${String(e)}`);
        timer = setTimeout(look, 2000);
        return;
      }
      if (!active) return;
      for (const { app, name, running } of next.items) {
        if (!app) continue;
        const phase = phases.get(app);
        if (running) phases.delete(app);
        else if (!phase && next.auto_start) void launch(app);
        else if (phase?.state === "starting" && Date.now() - phase.since > next.start_timeout_sec * 1000) {
          phases.set(app, { state: "failed", message: `${name} を起動しましたが、つながりません` });
        }
      }
      setServices(next);
      if (next.items.some((i) => i.app === "ollama" && i.running)) {
        const found = await fetchModels(port).catch(() => null);
        if (active && found) setModel(found.models.some((m) => m.name === found.current) ? "" : found.current);
      }
      // そろうまで見続ける（自分で入れたり起動したりしたら、案内が消えるように）
      if (active && next.items.some((i) => !i.running)) timer = setTimeout(look, next.poll_sec * 1000);
    };
    void look();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [port, launch]);

  const waiting = services?.items.filter((i) => !i.running) ?? [];
  if (!error && waiting.length === 0 && !model) return null;
  return (
    <section className="setup" aria-label="準備" aria-live="polite">
      {error && <p className="message fail">{error}</p>}
      {waiting.map((item) => <Waiting key={item.name} item={item} onLaunch={launch} />)}
      {model && (
        <div className="need">
          <p>翻訳モデル「{model}」が入っていません</p>
          <Link href="/settings" className="link">翻訳モデルを選ぶ</Link>
        </div>
      )}
    </section>
  );
}

function Waiting({ item: { app, name }, onLaunch }: { item: ServiceItem; onLaunch: (app: ServiceApp) => Promise<void> }) {
  const [failure, setFailure] = useState("");
  if (!app) return <p className="need">{name} の代わりのソフトにつながりません。起動しているか確かめてください</p>;
  const phase = phases.get(app);
  const start = (label: string) => <button type="button" onClick={() => void onLaunch(app)}>{label}</button>;
  if (phase?.state === "starting") return <p className="need">{name} を起動しています…（1分ほどかかることがあります）</p>;
  if (phase?.state === "missing") {
    return (
      <div className="need">
        <p>
          <strong>{PURPOSE[app]}に「{name}」（無料）が必要です。</strong>
          ダウンロードページから入れて、終わったら「もう一度試す」を押してください
          {failure && <span className="fail">（{failure}）</span>}
        </p>
        <button type="button" className="primary" onClick={() => openDownload(app).catch((e: unknown) => setFailure(String(e)))}>
          ダウンロードページを開く
        </button>
        {start("もう一度試す")}
      </div>
    );
  }
  return (
    <div className="need">
      <p>{phase?.state === "failed" ? phase.message : `${name} が起動していません`}</p>
      {start(phase ? "もう一度試す" : "起動する")}
    </div>
  );
}
