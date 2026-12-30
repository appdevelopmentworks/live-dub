"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  type EngineState, type Measured, type PastSession, exportTimes, fetchMeasured, fetchSessions, reason, watchEngine,
} from "../../lib/engine";
import { clock, date, duration } from "../../lib/time";
import { SessionList } from "../session-list";
import { percent } from "../voice-controls";
import { BarTable, LagOverTime, LagSpread } from "./charts";
import { ListeningPanel } from "./listening";
import { RatingPanel } from "./rating";

const LEVELS = ["ふつう", "速める", "縮める", "飛ばす"];
const NOT_SPOKEN: [string, string][] = [["skipped", "飛ばした文"], ["untranslated", "訳せなかった文"], ["unspoken", "読めなかった文"]];
const sec = (n: number) => `${n.toFixed(2)} 秒`;

function Tile({ name, value, note, goal }: { name: string; value: string; note?: string; goal?: [value: number, limit: number] }) {
  return (
    <div>
      <dt>{name}</dt>
      <dd>{value}</dd>
      {goal && <dd className="note"><span className={goal[0] <= goal[1] ? "ok" : "warn"}>{goal[0] <= goal[1] ? "✓ 目安どおり" : "△ 目安を超えた"}</span>（{goal[1]} 秒以内）</dd>}
      {note && <dd className="note">{note}</dd>}
    </div>
  );
}

function Lag({ m }: { m: Measured }) {
  if (!m.lag || !m.from_start) return <p className="message">読み上げた文がないので、遅れは出せません</p>;
  const drift = (m.last ?? 0) - (m.first ?? 0);
  const silent = NOT_SPOKEN.filter(([mode]) => m.modes[mode]).map(([mode, name]) => `${name} ${m.modes[mode]}`);
  return (
    <>
      <dl className="tiles">
        <Tile name="遅れの中央値" value={sec(m.lag.median)} goal={[m.lag.median, m.goals.goal_median_sec]} />
        <Tile name="遅れの9割の値" value={sec(m.lag.p90)} goal={[m.lag.p90, m.goals.goal_p90_sec]} />
        <Tile name="遅れの最大" value={sec(m.lag.max)} />
        <Tile name="話し始めから声が出るまで" value={sec(m.from_start.median)} note={`中央値。9割は ${sec(m.from_start.p90)}`} />
        {m.edges_overlap
          ? <Tile name="遅れの増え方" value="–" note="10分より長いセッションで出ます" />
          : <Tile name="遅れの増え方" value={`${drift >= 0 ? "+" : "−"}${sec(Math.abs(drift))}`} goal={[drift, m.goals.goal_drift_sec]} note="最初の5分と最後の5分の、中央値の差" />}
        {m.chars_per_sec !== null && <Tile name="1秒に読む字数" value={`${m.chars_per_sec.toFixed(1)} 字`} note={`1倍の速さに直した値。設定は ${m.assumed_chars_per_sec} 字`} />}
      </dl>
      <section>
        <h2>時間ごとの遅れ</h2>
        <p className="detail">点の1つが1文です。遅れは、話し終わってから声が出るまでの時間です{silent.length > 0 && `（ほかに、${silent.join("、")}）`}。</p>
        <LagOverTime points={m.points} median={m.lag.median} />
        <details>
          <summary>遅れの大きい順に、文を見る</summary>
          <table className="plain">
            <thead><tr><th scope="col">時刻</th><th scope="col">遅れ</th><th scope="col">文</th></tr></thead>
            <tbody>
              {[...m.points].sort((a, b) => b.lag_sec - a.lag_sec).map((p) => (
                <tr key={p.id}><td>{clock(p.at_sec * 1000)}</td><td>{sec(p.lag_sec)}</td><td className="text">{p.ja}<br /><span lang="en" className="detail">{p.en}</span></td></tr>
              ))}
            </tbody>
          </table>
        </details>
      </section>
      <section>
        <h2>遅れの分布</h2>
        <p className="detail">棒の上の数は、文の数です。</p>
        <LagSpread points={m.points} />
      </section>
      {m.sections && Object.keys(m.sections).length > 0 && (
        <section>
          <h2>区間ごとの内訳</h2>
          <p className="detail">上から順に進みます。平均を全部足すと、遅れの平均になります。</p>
          <BarTable head={["区間", "平均", "9割の値"]} show={sec}
            rows={Object.entries(m.sections).map(([name, s]) => ({ name, value: s.mean, more: sec(s.p90) }))} />
        </section>
      )}
      {m.levels && Object.keys(m.levels).length > 0 && (
        <section>
          <h2>遅れの制御の段階</h2>
          <p className="detail">それぞれの段階で扱った文の割合です。下の段階ほど、強く追いつこうとしています。</p>
          <BarTable head={["段階", "文の割合"]} show={percent} rows={LEVELS.map((name, i) => ({ name, value: m.levels?.[i] ?? 0 }))} />
        </section>
      )}
    </>
  );
}

function Detail({ port, session, onBack }: { port: number; session: PastSession; onBack: () => void }) {
  const [measured, setMeasured] = useState<Measured | null>(null);
  const [message, setMessage] = useState("");
  const [failure, setFailure] = useState("");
  useEffect(() => {
    fetchMeasured(port, session.id).then(setMeasured, (e: unknown) => setFailure(reason(e)));
  }, [port, session.id]);
  const save = async () => {
    setFailure("");
    setMessage("");
    try {
      setMessage(`書き出しました：${(await exportTimes(port, session.id)).path}`);
    } catch (e) {
      setFailure(reason(e));
    }
  };
  return (
    <>
      <header>
        <h1>{date(session.started_at)}</h1>
        <button type="button" onClick={onBack}>一覧に戻る</button>
      </header>
      <p className="detail">{session.source_name}・{duration(session.sec)}・{session.sentences} 文{session.note && `・${session.note}`}</p>
      {failure && <p className="message fail" role="alert">{failure}</p>}
      {measured && <Lag m={measured} />}
      <section>
        <h2>訳の評価</h2>
        <RatingPanel port={port} session={session.id} />
      </section>
      <section>
        <h2>書き出し</h2>
        <div className="row">
          <button type="button" disabled={!measured?.count} onClick={() => void save()}>文ごとの時刻を CSV で書き出す</button>
        </div>
        {message && <p className="path" role="status">{message}</p>}
      </section>
    </>
  );
}

export default function MeasurePage() {
  const [engine, setEngine] = useState<EngineState>({ status: "starting" });
  const [sessions, setSessions] = useState<PastSession[] | null>(null);
  const [open, setOpen] = useState<PastSession | "listening" | null>(null);
  const [failure, setFailure] = useState("");
  const port = engine.status === "ready" ? engine.port : null;

  useEffect(() => watchEngine(setEngine), []);
  useEffect(() => {
    if (port !== null) fetchSessions(port).then(setSessions, (e: unknown) => setFailure(reason(e)));
  }, [port]);
  useEffect(() => {
    window.scrollTo(0, 0); // 新しい WebView2 では Promise が返るので、返り値にしない
  }, [open]);

  if (port !== null && open) {
    return (
      <main className="past measure">
        {open === "listening" ? <ListeningPanel port={port} onBack={() => setOpen(null)} /> : <Detail port={port} session={open} onBack={() => setOpen(null)} />}
      </main>
    );
  }
  return (
    <main className="past measure">
      <header>
        <h1>測定</h1>
        <Link href="/" className="link">戻る</Link>
      </header>
      {engine.status === "stopped" && <p className="message fail" role="alert">{engine.message}</p>}
      {failure && <p className="message fail" role="alert">{failure}</p>}
      {!sessions && !failure && engine.status !== "stopped" && <p className="message" role="status">読み込んでいます…</p>}
      {sessions && (
        <>
          <section>
            <h2>読む速さの評価</h2>
            <p className="detail">いまの声で決まった文を聞き、聞き取れる速さを確かめます。</p>
            <div className="row"><button type="button" onClick={() => setOpen("listening")}>聞いて確かめる</button></div>
          </section>
          <section>
            <h2>遅れと訳の評価</h2>
            <p className="detail">セッションを選んでください。</p>
            <SessionList sessions={sessions} onOpen={setOpen} />
          </section>
        </>
      )}
    </main>
  );
}
