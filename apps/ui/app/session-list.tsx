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
            <span className="name">
              {s.source_name}
              {(s.note || s.voices > 0) && <span className="detail">{[s.note, s.voices > 0 && "音声あり"].filter(Boolean).join("、")}</span>}
            </span>
            <span className="figure">{duration(s.sec)}</span>
            <span className="figure">{s.sentences} 文</span>
            <span className="figure">{s.lag_sec !== null && `遅れ ${s.lag_sec.toFixed(1)} 秒`}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/** 開いたセッションの見出し */
export function SessionHead({ session: s, onBack }: { session: PastSession; onBack: () => void }) {
  return (
    <div className="head">
      <div>
        <h1>{date(s.started_at)}</h1>
        <p className="detail">{[s.source_name, duration(s.sec), `${s.sentences} 文`, s.note].filter(Boolean).join("、")}</p>
      </div>
      <button type="button" onClick={onBack}>一覧に戻る</button>
    </div>
  );
}
