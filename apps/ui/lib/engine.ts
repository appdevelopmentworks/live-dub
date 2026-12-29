import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

/** src-tauri/src/sidecar.rs の EngineState と同じ形 */
export type EngineState =
  | { status: "starting" }
  | { status: "ready"; port: number }
  | { status: "stopped"; message: string };

/** engine/livedub/check.py の CheckItem と同じ形 */
export type CheckItem = {
  group: string;
  name: string;
  status: "ok" | "warn" | "fail";
  detail: string;
  fix: string;
};

/** 読み上げている間の、元の音の大きさ（level は 1 で下げない、0 で消す） */
export type Duck = { enabled: boolean; level: number };

export type CheckResult = { ok: boolean; items: CheckItem[] };

/** engine の状態を受け取り続ける。戻り値を呼ぶとやめる。 */
export function watchEngine(onChange: (state: EngineState) => void): () => void {
  if (!isTauri()) {
    onChange({ status: "stopped", message: "LiveDub のウィンドウから開いてください（npm run tauri dev）" });
    return () => {};
  }
  let active = true;
  const report = (state: EngineState) => {
    if (active) onChange(state);
  };
  // 先に聞き始めてから今の状態を取る（間に起きた変化を取りこぼさない）
  const unlisten = listen<EngineState>("engine-state", (e) => report(e.payload));
  unlisten
    .then(() => invoke<EngineState>("engine_state"))
    .then(report)
    .catch((e: unknown) => report({ status: "stopped", message: `engine の状態を取れません: ${String(e)}` }));
  return () => {
    active = false;
    void unlisten.then((stop) => stop());
  };
}

export async function fetchCheck(port: number, signal: AbortSignal): Promise<CheckResult> {
  const res = await fetch(`http://127.0.0.1:${port}/api/check`, { signal });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as CheckResult;
}

/** engine/livedub/pipeline/runner.py が送るもの（使うものだけ） */
export type EngineEvent =
  | { type: "session"; state: "preparing" | "running" | "stopped" }
  | { type: "partial"; text: string }
  | { type: "source"; id: number; text: string; start_ms: number; filler: boolean }
  | { type: "translation"; id: number; text: string; mode: "full" | "summary" | "untranslated"; message?: string }
  | { type: "speaking"; event: "start" | "end" | "skipped" | "unspoken"; id: number; speed: number | null }
  | { type: "paused"; paused: boolean }
  | { type: "voice"; session: number; count: number }
  | { type: "lag"; median_sec: number; backlog_sec: number; sections: Record<string, number> }
  | { type: "status"; engine: "llm" | "tts" | "capture"; ok: boolean; message: string }
  | { type: "error"; message: string };

/** 元の音を下げる設定の初期値（config の [duck]） */
export async function fetchDuck(port: number): Promise<Duck> {
  const res = await fetch(`http://127.0.0.1:${port}/api/duck`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as Duck;
}

/** 切れたら1秒ごとにつなぎ直す。戻り値を呼ぶとやめる。 */
export function watchEvents(port: number, onEvent: (e: EngineEvent) => void): () => void {
  let active = true;
  let ws: WebSocket | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const open = () => {
    ws = new WebSocket(`ws://127.0.0.1:${port}/ws/events`);
    ws.onmessage = (m) => {
      if (active) onEvent(JSON.parse(String(m.data)) as EngineEvent);
    };
    ws.onclose = () => {
      if (active) timer = setTimeout(open, 1000);
    };
  };
  open();
  return () => {
    active = false;
    clearTimeout(timer);
    ws?.close();
  };
}

/** 失敗したら、画面に出せる文を投げる。 */
export async function post(port: number, path: string, body?: unknown): Promise<void> {
  const res = await fetch(`http://127.0.0.1:${port}/api/${path}`, {
    method: "POST",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (res.ok) return;
  const data = (await res.json().catch(() => null)) as { detail?: unknown } | null;
  throw new Error(typeof data?.detail === "string" ? data.detail : `HTTP ${res.status}`);
}

async function request<T>(port: number, path: string, method = "GET", body?: unknown): Promise<T> {
  const res = await fetch(`http://127.0.0.1:${port}/api/${path}`, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = (await res.json().catch(() => null)) as { detail?: unknown } | null;
  if (!res.ok) throw new Error(typeof data?.detail === "string" ? data.detail : `HTTP ${res.status}`);
  return data as T;
}

/** src-tauri/src/services.rs の Service と同じ名前 */
export type ServiceApp = "ollama" | "aivis";
/** app が null なら、公式のアプリではないもの（つなぐ先を変えている）。起動も案内もしない */
export type ServiceItem = { app: ServiceApp | null; name: string; running: boolean };
export type Services = { auto_start: boolean; start_timeout_sec: number; poll_sec: number; items: ServiceItem[] };
export type Settings = { "llm.model": string; "services.auto_start": boolean; "voice.save": boolean; "voice.export_dir": string };
/** downloads_dir は、voice.export_dir が空のときの書き出し先 */
export type SettingsView = Settings & { downloads_dir: string };
export type Models = { current: string; models: { name: string; size_gb: number }[] };
export type ExportedVoice = { path: string; sec: number; sentences: number; missing: number };
export type Trial = { model: string; results: { en: string; ja: string; sec: number; error: string }[] };

export const fetchServices = (port: number) => request<Services>(port, "services");
export const fetchSettings = (port: number) => request<SettingsView>(port, "settings");
export const saveSettings = (port: number, values: Partial<Settings>) => request<SettingsView>(port, "settings", "PUT", values);
export const fetchModels = (port: number) => request<Models>(port, "llm/models");
export const exportVoice = (port: number, session: number) => request<ExportedVoice>(port, `sessions/${session}/voice`, "POST");
export const tryModel = (port: number) => request<Trial>(port, "llm/try", "POST");

/** フォルダーを選ぶ窓を出す。やめたら null */
export const pickFolder = (start: string) => invoke<string | null>("pick_folder", { start });
export const startService = (service: ServiceApp) => invoke<"started" | "missing">("service_start", { service });
export const openDownload = (service: ServiceApp) => invoke<void>("service_download", { service });
