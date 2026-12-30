"use client";

import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { type CSSProperties, useEffect, useLayoutEffect, useReducer, useRef, useState } from "react";
import {
  type EngineState, type SettingsView, post, saveSettings, showSample, watchEngine, watchEvents, watchSample, watchSettings,
} from "../../lib/engine";
import { EMPTY, nowShowing, reduce } from "../../lib/subtitles";

const SMALLEST = 0.5;
const SAMPLE_LINE = { ja: "この大きさで、いま読んでいる文が出ます。", en: "This is how the subtitles will look." };

const report = (e: unknown) => console.error(e); // 小窓には出さない。同じ失敗はメイン画面にも出る

/** 字幕の小窓（src-tauri/src/overlay.rs）。窓は隠れたまま動いていて、出すかどうかをここで決める。 */
export default function OverlayPage() {
  const [engine, setEngine] = useState<EngineState>({ status: "starting" });
  const [settings, setSettings] = useState<SettingsView | null>(null);
  const [view, dispatch] = useReducer(reduce, EMPTY);
  const [sample, setSample] = useState(false);
  const [resized, setResized] = useState(0);
  const text = useRef<HTMLDivElement>(null);
  const port = engine.status === "ready" ? engine.port : null;

  useEffect(() => watchEngine(setEngine), []);
  useEffect(() => watchSample(setSample), []);
  useEffect(() => (port === null ? undefined : watchEvents(port, dispatch)), [port]);
  useEffect(() => (port === null ? undefined : watchSettings(port, setSettings, report)), [port]);
  useEffect(() => {
    const changed = () => setResized((n) => n + 1);
    addEventListener("resize", changed);
    return () => removeEventListener("resize", changed);
  }, []);

  const running = port !== null && view.session !== "stopped";
  const show = settings !== null && (sample || (running && settings["overlay.enabled"]));
  const onTop = settings?.["overlay.always_on_top"] ?? true;
  useEffect(() => {
    if (settings !== null) invoke("overlay_show", { show, onTop }).catch(report);
  }, [settings !== null, show, onTop]);

  const close = () => {
    if (sample) void showSample(false);
    else if (port !== null) saveSettings(port, { "overlay.enabled": false }).catch(report);
  };
  const latest = useRef(close);
  latest.current = close;
  useEffect(() => {
    const unlisten = listen("overlay-close", () => latest.current());
    return () => void unlisten.then((stop) => stop());
  }, []);

  const line = sample ? SAMPLE_LINE : nowShowing(view);
  const waiting = view.session === "preparing" ? "モデルを準備しています…" : "聞き取っています…";
  const ja = line ? line.ja : waiting;
  const en = line && (settings?.["overlay.show_en"] || !line.ja) ? line.en : "";
  const [fontJa, fontEn] = [settings?.["overlay.font_ja_px"] ?? 28, settings?.["overlay.font_en_px"] ?? 16];

  // 窓に入りきらない長い文は、収まるまで字を小さくする
  useLayoutEffect(() => {
    const el = text.current;
    if (!el) return;
    for (let scale = 1; ; scale -= 0.05) {
      el.style.setProperty("--scale", scale.toFixed(2));
      if (scale <= SMALLEST || el.scrollHeight <= el.clientHeight) return;
    }
  }, [ja, en, fontJa, fontEn, resized, show]);

  const style = {
    "--opacity": settings?.["overlay.opacity"] ?? 0.7, "--ja": `${fontJa}px`, "--en": `${fontEn}px`,
  } as CSSProperties;
  return (
    <main className="overlay" style={style} data-tauri-drag-region="">
      <div className="overlay-text" ref={text} data-tauri-drag-region="">
        {ja && <p className={line ? "ja" : "ja waiting"} data-tauri-drag-region="">{ja}</p>}
        {en && <p className="en" lang="en" data-tauri-drag-region="">{en}</p>}
      </div>
      <div className="overlay-buttons">
        {!sample && view.session === "running" && port !== null && (
          <button type="button" onClick={() => post(port, "speak/toggle").catch(report)}>{view.paused ? "読み上げを再開" : "一時停止"}</button>
        )}
        <button type="button" onClick={close}>閉じる</button>
      </div>
    </main>
  );
}
