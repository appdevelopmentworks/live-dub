import { invoke, isTauri } from "@tauri-apps/api/core";
import { emit, listen } from "@tauri-apps/api/event";

const SETTINGS_CHANGED = "settings-changed";
const SAMPLE = "overlay-sample";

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

/** body がファイルなら、中身をそのまま送る */
async function request<T>(port: number, path: string, method = "GET", body?: unknown): Promise<T> {
  const json = body !== undefined && !(body instanceof Blob);
  const res = await fetch(`http://127.0.0.1:${port}/api/${path}`, {
    method,
    headers: json ? { "Content-Type": "application/json" } : {},
    body: json ? JSON.stringify(body) : (body as Blob | undefined),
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
type NumberKey =
  | "llm.context_pairs" | "tts.base_speed" | "tts.max_speed" | "vad.silence_end_ms" | "vad.max_segment_sec"
  | "pacing.summary_lag_sec" | "pacing.max_lag_sec" | "duck.release_ms"
  | "overlay.opacity" | "overlay.font_ja_px" | "overlay.font_en_px";
/** engine/livedub/settings.py の EDITABLE と同じ項目 */
export type Settings = Record<NumberKey, number> & {
  "asr.model": string; "llm.model": string; "llm.style": "desu_masu" | "da_dearu";
  "tts.speaker_name": string; "tts.style_name": string; "tts.output_device": string;
  "asr.partial_enabled": boolean; "pacing.skip_enabled": boolean; "hotkeys.pause_speak": string;
  "overlay.enabled": boolean; "overlay.always_on_top": boolean; "overlay.show_en": boolean;
  "services.auto_start": boolean; "voice.save": boolean; "export.dir": string;
};
export type Range = { min: number; max: number; initial: number };
/** downloads_dir は、export.dir が空のときの書き出し先 */
export type SettingsView = Settings & { downloads_dir: string; ranges: Record<NumberKey, Range> };
export type Voice = { speaker_name: string; style_name: string };
/** current が null なら、選んだ声がなくなっている */
export type Speakers = { current: Voice | null; voices: Voice[] };
export type Models = { current: string; models: { name: string; size_gb: number }[] };
export type Download = { name: string; status: "running" | "done" | "failed"; done: number; total: number; message: string };
/** size_gb と vram_gb が null なら、設定ファイルに直接書いたモデル */
export type AsrModel = { name: string; installed: boolean; size_gb: number | null; vram_gb: number | null };
export type AsrModels = { current: string; models: AsrModel[]; download: Download | null };
export type Setup = { gpu: { ok: boolean; detail: string; fix: string }; asr: AsrModels };
export type Term = { en: string; ja: string; note: string };
/** note を省くと今のメモを残す。instead_of は、英語を直す前の語 */
export type TermChange = { en: string; ja: string; note?: string; instead_of?: string };
export type PastSession = {
  id: number; started_at: string; source_name: string; note: string; sec: number; sentences: number; voices: number; lag_sec: number | null;
};
export type PastLine = { id: number; start_ms: number; en: string; ja: string; mode: string };
export type SubtitleFormat = "srt-ja" | "srt-en" | "srt-both" | "md";
export type ExportedVoice = { path: string; sec: number; sentences: number; missing: number };
export type Trial = { model: string; results: { en: string; ja: string; sec: number; error: string }[] };

export type LagPoint = { id: number; at_sec: number; lag_sec: number; en: string; ja: string };
type Spread = { median: number; p90: number; max: number };
/** engine/livedub/measure.py の view。読み上げた文がなければ lag は null で、下の「?」の項目もない */
export type Measured = {
  count: number; spoken: number; modes: Record<string, number>; points: LagPoint[];
  chars_per_sec: number | null; assumed_chars_per_sec: number;
  goals: { goal_median_sec: number; goal_p90_sec: number; goal_drift_sec: number };
  lag: Spread | null; from_start?: Spread; first?: number; last?: number; edges_overlap?: boolean;
  sections?: Record<string, { mean: number; p90: number }>; levels?: Record<string, number>;
};
/** 言葉が同じ訳は1つにまとまっている（translations はその番号） */
export type RatingItem = { utterance_id: number; en: string; ja: string; translations: number[]; score: number | null };
export type RatingResult = {
  own: boolean; model: string; think: string; mode: "full" | "summary"; count: number; mean: number; scores: number[];
};
export type Rating = { items: RatingItem[]; results: RatingResult[]; goal: number };
export type Heard = "ok" | "partly" | "no";
export type ListenItem = { index: number; speed: number; text: string; result: Heard | null };
export type Listening = { voice: string; items: ListenItem[]; results: ({ speed: number } & Record<Heard, number>)[] };

export const fetchMeasured = (port: number, id: number) => request<Measured>(port, `sessions/${id}/measure`);
export const exportTimes = (port: number, id: number) => request<{ path: string }>(port, `sessions/${id}/times`, "POST");
export const fetchRating = (port: number, id: number) => request<Rating>(port, `sessions/${id}/ratings`);
export const rate = (port: number, id: number, item: RatingItem, score: number) =>
  request<Rating>(port, `sessions/${id}/ratings`, "PUT", { utterance_id: item.utterance_id, translations: item.translations, score });
export const fetchListening = (port: number) => request<Listening>(port, "listening");
/** 読み終わったら返る */
export const playListening = (port: number, { index, speed }: ListenItem) => request<unknown>(port, "listening/play", "POST", { index, speed });
export const saveHeard = (port: number, { index, speed }: ListenItem, result: Heard) =>
  request<Listening>(port, "listening", "PUT", { index, speed, result });
export const clearListening = (port: number) => request<Listening>(port, "listening", "DELETE");

export const fetchServices = (port: number) => request<Services>(port, "services");
export const fetchSettings = (port: number) => request<SettingsView>(port, "settings");
/** 保存して、開いているほかの窓にも知らせる */
export async function saveSettings(port: number, values: Partial<Settings>): Promise<SettingsView> {
  const saved = await request<SettingsView>(port, "settings", "PUT", values);
  await emit(SETTINGS_CHANGED, saved);
  return saved;
}
/** 設定を読み、どの窓で変えられても受け取り続ける。戻り値を呼ぶとやめる。 */
export function watchSettings(port: number, onChange: (settings: SettingsView) => void, onFailure: (e: unknown) => void): () => void {
  let active = true;
  const unlisten = listen<SettingsView>(SETTINGS_CHANGED, (e) => active && onChange(e.payload));
  unlisten.then(() => fetchSettings(port)).then((s) => active && onChange(s), (e: unknown) => active && onFailure(e));
  return () => {
    active = false;
    void unlisten.then((stop) => stop());
  };
}
/** 字幕の小窓の見本を出す、またはしまう */
export async function showSample(on: boolean): Promise<void> {
  if (isTauri()) await emit(SAMPLE, on);
}
export function watchSample(onChange: (on: boolean) => void): () => void {
  const unlisten = listen<boolean>(SAMPLE, (e) => onChange(e.payload));
  return () => void unlisten.then((stop) => stop());
}
export const fetchModels = (port: number) => request<Models>(port, "llm/models");
export const fetchSetup = (port: number) => request<Setup>(port, "setup");
export const fetchAsrModels = (port: number) => request<AsrModels>(port, "asr/models");
/** Hugging Face から取り始める。すぐ返る */
export const downloadModel = (port: number, name: string) => request<AsrModels>(port, "asr/download", "POST", { name });
export const cancelDownload = (port: number) => request<AsrModels>(port, "asr/download/cancel", "POST");
export const fetchSpeakers = (port: number) => request<Speakers>(port, "tts/speakers");
export const fetchDevices = (port: number) => request<{ current: string; devices: string[] }>(port, "tts/devices");
export const previewVoice = (port: number, fastest: boolean) => request<unknown>(port, "tts/preview", "POST", { fastest });
export const exportVoice = (port: number, session: number) => request<ExportedVoice>(port, `sessions/${session}/voice`, "POST");
export const fetchGlossary = (port: number) => request<Term[]>(port, "glossary");
export const putTerm = (port: number, term: TermChange) => request<Term[]>(port, "glossary", "PUT", term);
export const deleteTerm = (port: number, en: string) => request<Term[]>(port, `glossary?en=${encodeURIComponent(en)}`, "DELETE");
export const exportGlossary = (port: number) => request<{ path: string }>(port, "glossary/export", "POST");
export const importGlossary = (port: number, file: File) =>
  request<{ added: number; changed: number; skipped: number }>(port, "glossary/import", "POST", file);
export const fetchSessions = (port: number) => request<PastSession[]>(port, "sessions");
export const fetchLines = (port: number, id: number) => request<PastLine[]>(port, `sessions/${id}`);
export const deleteSession = (port: number, id: number) => request<unknown>(port, `sessions/${id}`, "DELETE");
export const exportSubtitles = (port: number, id: number, format: SubtitleFormat) =>
  request<{ path: string }>(port, `sessions/${id}/export?format=${format}`, "POST");
export const tryModel = (port: number) => request<Trial>(port, "llm/try", "POST");

/** フォルダーを選ぶ窓を出す。やめたら null */
export const pickFolder = (start: string) => invoke<string | null>("pick_folder", { start });
/** 読み上げの一時停止のショートカットを登録し直す。空なら使わない */
export const setHotkey = (keys: string) => invoke<void>("hotkey_set", { keys });
export const startService = (service: ServiceApp) => invoke<"started" | "missing">("service_start", { service });
export const openDownload = (service: ServiceApp) => invoke<void>("service_download", { service });

/** 画面に出す、失敗の理由 */
export const reason = (e: unknown) => (e instanceof Error ? e.message : String(e));
