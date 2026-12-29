import { invoke } from "@tauri-apps/api/core";
import { post } from "./engine";

/** src-tauri/src/sessions.rs の AudioApp と同じ形 */
export type AudioApp = { pid: number; exe: string; title: string; active: boolean };

/** 選んだ取り込み元。アプリは pid が起動のたびに変わるので、覚えておくのは実行ファイル名 */
export type Choice = `app:${string}` | "all" | "file";

export function audioApps(): Promise<AudioApp[]> {
  return invoke<AudioApp[]>("audio_apps");
}

export function appLabel(app: AudioApp): string {
  const name = app.title ? `${app.title}（${app.exe}）` : app.exe;
  return app.active ? `♪ ${name}` : name;
}

/** engine のセッションを始めてから、録音を始める。録音できなければセッションも止める。 */
export async function startCapture(port: number, app: AudioApp | null): Promise<void> {
  const mode = app ? "process_include" : "process_exclude";
  await post(port, "session/start", { source: mode, name: app ? app.exe : "LiveDub 以外の全部の音" });
  try {
    await invoke("capture_start", { mode, pid: app?.pid ?? null });
  } catch (e) {
    await post(port, "session/stop").catch(() => {}); // もう止まっていれば、それでよい
    throw e;
  }
}
