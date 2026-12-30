"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Progress } from "./asr-models";
import {
  type Models, type ServiceApp, type ServiceItem, type Services, type Setup, type Speakers,
  fetchModels, fetchServices, fetchSetup, fetchSpeakers, openDownload, startService,
} from "../lib/engine";

type Phase = { state: "starting"; since: number } | { state: "missing" } | { state: "failed"; message: string };

/** 画面を行き来しても、同じアプリを何度も起動しないように、画面の外で覚えておく */
const phases = new Map<ServiceApp, Phase>();

const PURPOSE: Record<ServiceApp, string> = { ollama: "翻訳", aivis: "日本語の読み上げ" };

/** 始めるのに要るものを確かめ、起動するか、次にすることを案内する。そろっていれば何も出さない。 */
export function SetupPanel({ port }: { port: number }) {
  const [services, setServices] = useState<Services | null>(null);
  const [setup, setSetup] = useState<Setup | null>(null);
  const [models, setModels] = useState<Models | null>(null);
  const [speakers, setSpeakers] = useState<Speakers | null>(null);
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
      const up = (app: ServiceApp) => next.items.some((i) => i.app === app && i.running);
      const [ready, llm, voices] = await Promise.all([
        fetchSetup(port).catch(() => null),
        up("ollama") ? fetchModels(port).catch(() => null) : null,
        up("aivis") ? fetchSpeakers(port).catch(() => null) : null,
      ]);
      if (!active) return;
      setSetup(ready);
      setModels(llm);
      setSpeakers(voices);
      // そろうまで見続ける（自分で入れたり起動したりしたら、案内が消えるように）
      const complete = next.items.every((i) => i.running) && ready && hasAsr(ready) && (!llm || hasLlm(llm)) && voices?.current !== null;
      if (!complete) timer = setTimeout(look, next.poll_sec * 1000);
    };
    void look();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [port, launch]);

  const waiting = services?.items.filter((i) => !i.running) ?? [];
  const noGpu = setup && !setup.gpu.ok ? setup.gpu : null;
  const noAsr = setup && !hasAsr(setup) ? setup.asr : null;
  const noModel = models && !hasLlm(models) ? models.current : "";
  const noVoice = speakers?.current === null;
  if (!error && waiting.length === 0 && !noGpu && !noAsr && !noModel && !noVoice) return null;
  // 本人がすることがあるときだけ、済んでいるものも並べる（起動を待っているだけなら出さない）
  const toDo = noGpu || noAsr || noModel || noVoice || waiting.some(({ app }) => !app || phases.get(app)?.state !== "starting");
  const ready = [
    setup?.gpu.ok && "GPU", setup && !noAsr && `文字起こし（${setup.asr.current}）`,
    models && !noModel && `翻訳（${models.current}）`, speakers?.current && `読み上げ（${speakers.current.speaker_name}）`,
  ].filter(Boolean);
  return (
    <section className="setup" aria-label="準備" aria-live="polite">
      {error && <p className="message fail">{error}</p>}
      {toDo && ready.length > 0 && <p className="detail">✓ 使えるもの：{ready.join("、")}</p>}
      {noGpu && <p className="need"><span><strong>GPU が使えません。</strong>{noGpu.detail}<br />{noGpu.fix}</span></p>}
      {noAsr && (
        <div className="need">
          {noAsr.download?.status === "running" ? <Progress download={noAsr.download} /> : (
            <p>
              <strong>文字起こしのモデルが必要です。</strong>
              「{noAsr.current}」{size(noAsr) && `（約 ${size(noAsr)} GB）`}を、設定画面でダウンロードしてください
              {noAsr.download?.status === "failed" && <span className="fail">（{noAsr.download.message}）</span>}
            </p>
          )}
          <Link href="/settings#asr" className="link">設定を開く</Link>
        </div>
      )}
      {waiting.map((item) => <Waiting key={item.name} item={item} onLaunch={launch} />)}
      {noModel && (
        <div className="need">
          <p>翻訳モデル「{noModel}」が入っていません</p>
          <Link href="/settings" className="link">翻訳モデルを選ぶ</Link>
        </div>
      )}
      {noVoice && <p className="need">選んだ声が AivisSpeech に見つかりません。下の「声」で選び直してください</p>}
    </section>
  );
}

const hasAsr = ({ asr }: Setup) => asr.models.some((m) => m.name === asr.current && m.installed);
const hasLlm = (m: Models) => m.models.some((x) => x.name === m.current);
const size = (asr: Setup["asr"]) => asr.models.find((m) => m.name === asr.current)?.size_gb;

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
