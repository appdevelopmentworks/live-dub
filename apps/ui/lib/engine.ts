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
