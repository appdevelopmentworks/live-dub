"use client";

import { type FormEvent, useEffect, useReducer, useRef, useState } from "react";
import { type AudioApp, type Choice, appLabel, audioApps, startCapture } from "../lib/capture";
import { invoke } from "@tauri-apps/api/core";
import {
  type Duck, type EngineState, type Settings, type SettingsView,
  fetchDuck, post, reason, saveSettings, setHotkey, showSample, watchEngine, watchEvents, watchSettings,
} from "../lib/engine";
import { EMPTY, type Line, reduce } from "../lib/subtitles";
import { clock } from "../lib/time";
import { SetupPanel } from "./setup-panel";
import { TermDialog } from "./term-dialog";
import { TopBar } from "./top-bar";
import { Slider, VoicePicker, times } from "./voice-controls";
import { VoicePanel } from "./voice-panel";

const FILE_KEY = "livedub.file";
const CHOICE_KEY = "livedub.source";
const DUCK_KEY = "livedub.duck";
const APPS_INTERVAL_MS = 3000;
const STATE = { stopped: "停止中", preparing: "準備中", running: "通訳中" };

export default function MainPage() {
  const [engine, setEngine] = useState<EngineState>({ status: "starting" });
  const [view, dispatch] = useReducer(reduce, EMPTY);
  const [file, setFile] = useState("");
  const [choice, setChoice] = useState<Choice | "">("");
  const [apps, setApps] = useState<AudioApp[]>([]);
  const [settings, setSettings] = useState<SettingsView | null>(null);
  const [failure, setFailure] = useState("");
  const [duck, setDuck] = useState<Duck | null>(null);
  const [follow, setFollow] = useState(true);
  const [adding, setAdding] = useState<{ word: string; line: Line } | null>(null);
  const list = useRef<HTMLDivElement>(null);
  const port = engine.status === "ready" ? engine.port : null;

  const idle = view.session === "stopped";

  useEffect(() => {
    setFile(localStorage.getItem(FILE_KEY) ?? "");
    setChoice((localStorage.getItem(CHOICE_KEY) ?? "") as Choice | "");
  }, []);
  useEffect(() => {
    if (port === null || !idle) return;
    let active = true;
    const refresh = () =>
      audioApps().then((a) => active && setApps(a), (e: unknown) => active && setFailure(String(e)));
    void refresh();
    const timer = setInterval(refresh, APPS_INTERVAL_MS);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [port, idle]);
  useEffect(() => watchEngine(setEngine), []);
  useEffect(() => {
    // 組み込み版では、設定から戻ると画面全体が読み直され、設定の側の後片付けが動かない
    void showSample(false);
  }, []);
  useEffect(() => (port === null ? undefined : watchEvents(port, dispatch)), [port]);
  useEffect(() => {
    if (port === null) return;
    const saved = localStorage.getItem(DUCK_KEY);
    if (saved) setDuck(JSON.parse(saved) as Duck);
    else fetchDuck(port).then(setDuck, (e: unknown) => setFailure(String(e)));
  }, [port]);
  useEffect(() => {
    if (duck) invoke("duck_set", duck).catch((e: unknown) => setFailure(String(e)));
  }, [duck]);
  const hotkey = settings?.["hotkeys.pause_speak"];
  useEffect(() => (port === null ? undefined : watchSettings(port, setSettings, (e) => setFailure(reason(e)))), [port]);
  useEffect(() => {
    if (hotkey !== undefined) setHotkey(hotkey).catch((e: unknown) => setFailure(reason(e)));
  }, [hotkey]);
  useEffect(() => {
    if (follow && list.current) list.current.scrollTop = list.current.scrollHeight;
  }, [view.lines, view.partial, follow]);

  const run = async (action: (port: number) => Promise<void>): Promise<boolean> => {
    if (port === null) return false;
    setFailure("");
    try {
      await action(port);
      return true;
    } catch (e) {
      setFailure(e instanceof Error ? e.message : String(e));
      return false;
    }
  };
  const send = (path: string, body?: unknown) => run((p) => post(p, path, body));
  // 同じアプリが2つ動いているときは、音を出しているほう（一覧は音を出している順）
  const app = apps.find((a) => choice === `app:${a.exe}`) ?? null;
  const ready = choice === "all" || (choice === "file" ? file.trim() !== "" : app !== null);
  const start = (e: FormEvent) => {
    e.preventDefault();
    localStorage.setItem(CHOICE_KEY, choice);
    localStorage.setItem(FILE_KEY, file);
    setFollow(true);
    void (choice === "file" ? send("session/start", { source: "file", file }) : run((p) => startCapture(p, app)));
  };
  const changeDuck = (next: Duck) => {
    localStorage.setItem(DUCK_KEY, JSON.stringify(next));
    setDuck(next);
  };
  const save = (values: Partial<Settings>) => run(async (p) => setSettings(await saveSettings(p, values)));

  const lagLevel = view.lagSec === null ? "" : view.lagSec > 8 ? "fail" : view.lagSec > 4 ? "warn" : "ok";
  const problems = [
    engine.status === "stopped" ? engine.message : "", failure, view.error, view.down.capture ?? "", view.down.llm ?? "", view.down.tts ?? "",
  ].filter(Boolean);

  return (
    <>
      <TopBar here="/">
        <dl className="numbers" aria-label="いまの様子">
          <div><dt className="hidden">状態</dt><dd className={`state ${port === null ? "" : view.session}`}>{port === null ? "起動中" : view.paused ? "読み上げを一時停止中" : STATE[view.session]}</dd></div>
          {view.lagSec !== null && <div><dt>遅れ</dt><dd className={lagLevel}>{view.lagSec.toFixed(1)} 秒</dd></div>}
          {view.backlogSec !== null && <div><dt>たまり</dt><dd>{view.backlogSec.toFixed(1)} 秒</dd></div>}
          {view.speed !== null && <div><dt>いまの速さ</dt><dd>{view.speed.toFixed(2)} 倍</dd></div>}
        </dl>
      </TopBar>
      <main className="player">
        <h1 className="hidden">通訳</h1>
        <div className="notices">
          {port !== null && idle && <SetupPanel port={port} />}
          {port !== null && idle && view.voice && <VoicePanel key={view.voice.session} port={port} {...view.voice} />}
          {problems.map((p) => <p key={p} className="message fail" role="alert">{p}</p>)}
        </div>
        <div className="stage">
          <div className="history" ref={list} tabIndex={0} aria-label="字幕の履歴"
            onScroll={(e) => {
              const el = e.currentTarget;
              setFollow(el.scrollHeight - el.scrollTop - el.clientHeight < 40);
            }}>
            {view.lines.length === 0 && !view.partial && (
              <p className="empty">{view.session === "preparing" ? "モデルを準備しています。はじめは30秒ほどかかります" : "動画を再生すると、そのアプリが「取り込み元」に出ます。選んで「開始」を押してください"}</p>
            )}
            {view.lines.map((l) => (
              <article key={l.id} className={l.speaking ? "line speaking" : "line"}
                onContextMenu={(e) => {
                  e.preventDefault();
                  setAdding({ word: String(getSelection() ?? "").trim(), line: l });
                }}>
                <time>{clock(l.startMs)}</time>
                <div>
                  <p lang="en" className="en">{l.en}</p>
                  <p className="ja"><span>{l.ja}</span>{l.mark && <span className="mark">{l.mark}</span>}</p>
                </div>
              </article>
            ))}
            {view.partial && <article className="line"><time /><p lang="en" className="en partial">{view.partial}</p></article>}
          </div>
          {!follow && <button type="button" className="latest" onClick={() => setFollow(true)}>最新へ</button>}
        </div>
        <section className="desk" aria-label="操作">
          <form className="controls" onSubmit={start}>
            <label>
              <span>取り込み元</span>
              <select value={choice} onChange={(e) => setChoice(e.target.value as Choice)} disabled={!idle}>
                <option value="" disabled>選んでください</option>
                {choice.startsWith("app:") && !app && (
                  <option value={choice}>{choice.slice(4)}（まだ音を出していません）</option>
                )}
                {apps.filter((a, i) => apps.findIndex((b) => b.exe === a.exe) === i).map((a) => (
                  <option key={a.pid} value={`app:${a.exe}`}>{appLabel(a)}</option>
                ))}
                <option value="all">LiveDub 以外の全部の音</option>
                <option value="file">ファイルを開く…</option>
              </select>
            </label>
            {choice === "file" && <label>
              <span>音声・動画ファイルの場所</span>
              <input value={file} onChange={(e) => setFile(e.target.value)} disabled={!idle} spellCheck={false}
                placeholder="例：C:\動画\講座.mp4" />
            </label>}
            {idle ? (
              <button type="submit" className="primary" disabled={port === null || !ready}>開始</button>
            ) : (
              <button type="button" onClick={() => void send("session/stop")}>停止</button>
            )}
            <button type="button" disabled={view.session !== "running"} onClick={() => void send("speak/toggle")}>
              {view.paused ? "読み上げを再開" : "読み上げを一時停止"}
              {hotkey && <kbd>{hotkey}</kbd>}
            </button>
          </form>
          <div className="tuning">
            <label className="voice-choice">
              <span>声</span>
              <VoicePicker port={port} onFailure={setFailure} />
            </label>
            {settings && (
              <Slider label="速さ" show={times} value={settings["tts.base_speed"]} range={settings.ranges["tts.base_speed"]}
                onCommit={(v) => save({ "tts.base_speed": v })} />
            )}
            {duck && choice !== "file" && (
              <div className="duck">
                <label className="check">
                  <input type="checkbox" checked={duck.enabled} onChange={(e) => changeDuck({ ...duck, enabled: e.target.checked })} />
                  <span>元の音を下げる</span>
                </label>
                <label className="level">
                  <span className="hidden">読み上げの間の、元の音の大きさ</span>
                  <input type="range" min={0} max={100} step={5} value={Math.round(duck.level * 100)} disabled={!duck.enabled}
                    onChange={(e) => changeDuck({ ...duck, level: Number(e.target.value) / 100 })} />
                  <output>{Math.round(duck.level * 100)}%</output>
                </label>
                {duck.enabled && duck.level === 0 && <p className="note">消している間は、文字起こしが止まります</p>}
              </div>
            )}
            {settings && (
              <label className="check">
                <input type="checkbox" checked={settings["overlay.enabled"]} onChange={(e) => void save({ "overlay.enabled": e.target.checked })} />
                <span>字幕の小窓を出す</span>
              </label>
            )}
          </div>
        </section>
        {port !== null && adding && (
          <TermDialog port={port} word={adding.word} sentence={adding.line} onClose={() => setAdding(null)} />
        )}
      </main>
    </>
  );
}
