import type { EngineEvent } from "./engine";

export type Line = {
  id: number;
  startMs: number;
  en: string;
  ja: string;
  mark: "" | "要約" | "省略" | "訳せませんでした" | "読み上げなし";
  speaking: boolean;
};

export type View = {
  session: "preparing" | "running" | "stopped";
  /** 読み上げを一時停止している */
  paused: boolean;
  lines: Line[];
  partial: string;
  lagSec: number | null;
  backlogSec: number | null;
  speed: number | null;
  down: Partial<Record<"llm" | "tts" | "capture", string>>;
  error: string;
  /** 小窓に出す文。読んでいる文か、最後に読んだ文 */
  current: number | null;
  /** 直前のセッションで保存した読み上げの音声 */
  voice: { session: number; count: number } | null;
};

export const EMPTY: View = {
  session: "stopped", paused: false, lines: [], partial: "", lagSec: null, backlogSec: null, speed: null, down: {}, error: "", current: null, voice: null,
};

const MAX_LINES = 500;

function patch(view: View, id: number, change: Partial<Line>): View {
  return { ...view, lines: view.lines.map((l) => (l.id === id ? { ...l, ...change } : l)) };
}

export function reduce(view: View, e: EngineEvent): View {
  switch (e.type) {
    case "session":
      if (e.state === "preparing") return { ...EMPTY, session: "preparing" };
      return { ...view, session: e.state, paused: e.state === "running" && view.paused, partial: "", lines: e.state === "stopped" ? view.lines.map((l) => ({ ...l, speaking: false })) : view.lines };
    case "partial":
      return { ...view, partial: e.text };
    case "source": {
      const line: Line = { id: e.id, startMs: e.start_ms, en: e.text, ja: "", mark: "", speaking: false };
      return { ...view, partial: "", lines: [...view.lines, line].slice(-MAX_LINES) };
    }
    case "translation": {
      const next = patch(view, e.id, {
        ja: e.text, mark: e.mode === "summary" ? "要約" : e.mode === "untranslated" ? "訳せませんでした" : "",
      });
      // 読み上げられることがないので、何も読んでいなければここで出す
      return e.mode === "untranslated" && !view.lines.some((l) => l.speaking) ? { ...next, current: e.id } : next;
    }
    case "speaking":
      if (e.event === "start") return { ...patch(view, e.id, { speaking: true }), speed: e.speed, current: e.id };
      if (e.event === "end") return patch(view, e.id, { speaking: false });
      if (e.event === "skipped") return patch(view, e.id, { speaking: false, mark: "省略" });
      return { ...patch(view, e.id, { speaking: false, mark: "読み上げなし" }), current: e.id };
    case "paused":
      return { ...view, paused: e.paused };
    case "voice":
      return { ...view, voice: { session: e.session, count: e.count } };
    case "lag":
      return { ...view, lagSec: e.median_sec, backlogSec: e.backlog_sec };
    case "status":
      return { ...view, down: { ...view.down, [e.engine]: e.ok ? undefined : e.message } };
    case "error":
      return { ...view, error: e.message };
  }
}

/** 字幕の小窓に出す文。読み上げを止めている間は、最新の訳 */
export function nowShowing(view: View): Line | null {
  if (view.paused) return view.lines.findLast((l) => l.ja) ?? null;
  return view.lines.find((l) => l.id === view.current) ?? null;
}
