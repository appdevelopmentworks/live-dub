"use client";

import { type KeyboardEvent, type ReactNode, useEffect, useId, useState } from "react";
import type { Range } from "../lib/engine";

/** 数値の欄。Enter を押すか、欄を離れたときに保存する。scale は、保存する値 ÷ 画面の値（ミリ秒を秒で見せるときは 1000）。 */
export function NumberField({ label, unit, step, scale = 1, value, range, onSave, children }: {
  label: string; unit: string; step: number; scale?: number; value: number; range: Range;
  onSave: (value: number) => Promise<boolean>; children: ReactNode;
}) {
  const id = useId();
  const shown = String(value / scale);
  const [draft, setDraft] = useState(shown);
  const [note, setNote] = useState("");
  useEffect(() => setDraft(shown), [shown]);
  const [min, max] = [range.min / scale, range.max / scale];
  const commit = async () => {
    setNote("");
    if (draft === shown) return;
    const next = draft.trim() === "" ? NaN : Number(draft);
    if (!(next >= min && next <= max)) {
      setNote(`${min}〜${max} ${unit}の間にしてください`);
      return setDraft(shown);
    }
    // 1000 倍で端数が出ないように丸める
    if (!(await onSave(scale === 1 ? next : Math.round(next * scale)))) setDraft(shown);
  };
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <span className="value">
        <input id={id} type="number" min={min} max={max} step={step} value={draft} aria-describedby={`${id}-help`}
          onChange={(e) => setDraft(e.target.value)} onBlur={() => void commit()}
          onKeyDown={(e) => e.key === "Enter" && void commit()} />
        {unit}
      </span>
      <p id={`${id}-help`} className="detail">{children}（初期値 {range.initial / scale} {unit}、{min}〜{max}）
        {note && <span className="status fail" role="alert"> {note}</span>}
      </p>
    </div>
  );
}

export function CheckField({ label, checked, disabled, onSave, children }: {
  label: string; checked: boolean; disabled?: boolean; onSave: (value: boolean) => Promise<boolean>; children?: ReactNode;
}) {
  const id = useId();
  return (
    <div>
      <label className="check">
        <input type="checkbox" checked={checked} disabled={disabled} aria-describedby={children ? id : undefined} onChange={(e) => void onSave(e.target.checked)} />
        <span>{label}</span>
      </label>
      {children && <p id={id} className="detail">{children}</p>}
    </div>
  );
}

/** 押したキーを「Ctrl+Alt+J」の形にする。修飾キーだけなら null、使えないキーなら ""。 */
function keysOf(e: KeyboardEvent): string | null {
  if (["Control", "Alt", "Shift", "Meta"].includes(e.key)) return null;
  const key = /^(?:Key([A-Z])|Digit(\d)|(F\d{1,2}))$/.exec(e.code);
  if (!key) return "";
  return [e.ctrlKey && "Ctrl", e.altKey && "Alt", e.shiftKey && "Shift", key[1] ?? key[2] ?? key[3]].filter(Boolean).join("+");
}

/** ショートカットの欄。選んでからキーを押すと、そのキーになる。 */
export function HotkeyField({ label, value, onSave }: { label: string; value: string; onSave: (keys: string) => Promise<boolean> }) {
  const id = useId();
  const [note, setNote] = useState("");
  const press = (e: KeyboardEvent) => {
    if (e.key === "Tab") return; // 次の欄へ移れるように
    e.preventDefault();
    const keys = keysOf(e);
    if (keys === null) return;
    if (keys === "" || !(e.ctrlKey || e.altKey)) return setNote("Ctrl か Alt と、英字・数字・F1〜F24 のどれかを組み合わせてください");
    setNote("");
    void onSave(keys);
  };
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <span className="value">
        <input id={id} readOnly value={value || "使わない"} aria-describedby={`${id}-help`} onKeyDown={press} onBlur={() => setNote("")} />
        {value && <button type="button" onClick={() => void onSave("")}>使わない</button>}
      </span>
      <p id={`${id}-help`} className="detail">
        欄を選んでから、使いたいキーを押してください（Ctrl か Alt との組み合わせ）。ほかのアプリを使っているときも効きます。
        {note && <span className="status fail" role="alert"> {note}</span>}
      </p>
    </div>
  );
}
