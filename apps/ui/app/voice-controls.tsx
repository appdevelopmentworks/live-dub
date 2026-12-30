"use client";

import { useEffect, useRef, useState } from "react";
import { type Range, type Speakers, type Voice, fetchSpeakers, reason, saveSettings } from "../lib/engine";

const RETRY_MS = 3000;
const COMMIT_MS = 300;

export const times = (speed: number) => `${speed.toFixed(2)} 倍`;
export const percent = (ratio: number) => `${Math.round(ratio * 100)}%`;

const same = (a: Voice, b: Voice) => a.speaker_name === b.speaker_name && a.style_name === b.style_name;

/** 読み上げの声を選ぶ。AivisSpeech が動き始めるまで、一覧を取り直し続ける。 */
export function VoicePicker({ port, disabled, onFailure }: { port: number | null; disabled?: boolean; onFailure: (message: string) => void }) {
  const [found, setFound] = useState<Speakers | null>(null);

  useEffect(() => {
    if (port === null) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const look = () =>
      fetchSpeakers(port).then((s) => active && setFound(s), () => {
        if (active) timer = setTimeout(look, RETRY_MS);
      });
    void look();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [port]);

  const choose = async (voice: Voice) => {
    if (port === null || !found) return;
    onFailure("");
    try {
      await saveSettings(port, { "tts.speaker_name": voice.speaker_name, "tts.style_name": voice.style_name });
      setFound({ ...found, current: voice });
    } catch (e) {
      onFailure(reason(e));
    }
  };
  const now = found?.current;
  return (
    <select aria-label="声" disabled={disabled || !found} value={found && now ? found.voices.findIndex((v) => same(v, now)) : ""}
      onChange={(e) => {
        const voice = found?.voices[Number(e.target.value)];
        if (voice) void choose(voice);
      }}>
      {!found && <option value="">AivisSpeech を待っています…</option>}
      {found && !now && <option value="" disabled>選んだ声が見つかりません。選び直してください</option>}
      {found?.voices.map((v, i) => <option key={`${v.speaker_name}|${v.style_name}`} value={i}>{v.speaker_name}（{v.style_name}）</option>)}
    </select>
  );
}

/** つまみ。動かすのをやめてから保存する。onCommit は、保存できなければ false を返す。 */
export function Slider({ label, value, range, show, onCommit }: {
  label: string; value: number; range: Range; show: (value: number) => string; onCommit: (value: number) => Promise<boolean>;
}) {
  const [draft, setDraft] = useState(value);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => setDraft(value), [value]);
  const change = (next: number) => {
    setDraft(next);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => void onCommit(next).then((ok) => ok || setDraft(value)), COMMIT_MS);
  };
  return (
    <label className="level">
      <span>{label}</span>
      <input type="range" min={range.min} max={range.max} step={0.05} value={draft} onChange={(e) => change(Number(e.target.value))} />
      <output>{show(draft)}</output>
    </label>
  );
}
