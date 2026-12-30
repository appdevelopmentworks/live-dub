import type { PastSession } from "../lib/engine";
import { date, duration } from "../lib/time";

/** 過去のセッション（新しい順）。履歴と測定で使う */
export function SessionList({ sessions, onOpen }: { sessions: PastSession[]; onOpen: (session: PastSession) => void }) {
  if (sessions.length === 0) return <p className="message">まだ記録がありません</p>;
  return (
    <ul className="sessions">
      {sessions.map((s) => (
        <li key={s.id}>
          <button type="button" onClick={() => onOpen(s)}>
            <strong>{date(s.started_at)}</strong>
            <span className="name">{s.source_name}{s.note && `（${s.note}）`}</span>
            <span className="detail">
              {duration(s.sec)}・{s.sentences} 文{s.lag_sec !== null && `・遅れ ${s.lag_sec.toFixed(1)} 秒`}{s.voices > 0 && "・音声あり"}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}
