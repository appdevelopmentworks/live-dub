"use client";

import { type KeyboardEvent, type PointerEvent, useEffect, useRef, useState } from "react";
import { bins, nearest, ticks } from "../../lib/chart";
import type { LagPoint } from "../../lib/engine";
import { clock } from "../../lib/time";

const TIME_STEPS = [10, 30, 60, 120, 300, 600, 1200, 1800, 3600];
const LEFT = 44;
const RIGHT = 28;

function useWidth() {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!box.current) return;
    setWidth(box.current.clientWidth); // はじめの幅は、描き替えの知らせを待たずに測る
    const watch = new ResizeObserver(([e]) => e && setWidth(e.contentRect.width));
    watch.observe(box.current);
    return () => watch.disconnect();
  }, []);
  return [box, width] as const;
}

/** 文ごとの遅れ。横は話し終わった時刻、縦は遅れ */
export function LagOverTime({ points, median }: { points: LagPoint[]; median: number }) {
  const [box, width] = useWidth();
  const [at, setAt] = useState(-1);
  const height = 260;
  const bottom = height - 28;
  const xTicks = ticks(Math.max(...points.map((p) => p.at_sec)), width < 500 ? 4 : 8, TIME_STEPS);
  const yTicks = ticks(Math.max(...points.map((p) => p.lag_sec)), 5);
  const x = (sec: number) => LEFT + (sec / (xTicks.at(-1) ?? 1)) * (width - LEFT - RIGHT);
  const y = (sec: number) => bottom - (sec / (yTicks.at(-1) ?? 1)) * (bottom - 20);
  const dots = points.map((p) => ({ x: x(p.at_sec), y: y(p.lag_sec) }));
  const point = points[at];
  const dot = dots[at];

  const move = (e: PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    setAt(nearest(dots, e.clientX - r.left, e.clientY - r.top));
  };
  const key = (e: KeyboardEvent) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    setAt(Math.min(points.length - 1, Math.max(0, at + step)));
  };
  return (
    <div className="chart" ref={box}>
      {width > 0 && (
        <svg width={width} height={height} tabIndex={0} role="img" onPointerMove={move} onPointerLeave={() => setAt(-1)} onKeyDown={key}
          onBlur={() => setAt(-1)} aria-label={`文ごとの遅れ。${points.length} 文、中央値 ${median.toFixed(1)} 秒。左右の矢印キーで1文ずつ読めます`}>
          {yTicks.map((t) => (
            <g key={t}>
              <line className={t === 0 ? "axis" : "grid"} x1={LEFT} x2={width - RIGHT} y1={y(t)} y2={y(t)} />
              <text x={LEFT - 8} y={y(t) + 4} textAnchor="end">{t}</text>
            </g>
          ))}
          <text x={12} y={12}>秒</text>
          {xTicks.map((t) => <text key={t} x={x(t)} y={height - 8} textAnchor="middle">{clock(t * 1000)}</text>)}
          {dots.map((d, i) => <circle key={points[i]?.id} className="dot" cx={d.x} cy={d.y} r={4} />)}
          <line className="reference" x1={LEFT} x2={width - RIGHT} y1={y(median)} y2={y(median)} />
          <text className="reference-name" x={width - RIGHT} y={y(median) - 6} textAnchor="end">中央値 {median.toFixed(1)} 秒</text>
          {dot && <circle className="dot on" cx={dot.x} cy={dot.y} r={7} />}
        </svg>
      )}
      {point && dot && (
        <div className="tip" role="status" style={{ top: dot.y + 12, ...(dot.x < width / 2 ? { left: dot.x } : { right: width - dot.x }) }}>
          <strong>{point.lag_sec.toFixed(1)} 秒</strong> <span className="detail">{clock(point.at_sec * 1000)}</span>
          <p>{point.ja}</p>
        </div>
      )}
    </div>
  );
}

/** 遅れの分布。文の数を棒の上に出すので、縦の目盛りは付けない */
export function LagSpread({ points }: { points: LagPoint[] }) {
  const [box, width] = useWidth();
  const columns = bins(points.map((p) => p.lag_sec), 14);
  const most = Math.max(...columns.map((c) => c.count));
  const height = 180;
  const bottom = height - 28;
  const slot = (width - LEFT - RIGHT) / columns.length;
  const bar = Math.min(24, slot - 2);
  return (
    <div className="chart" ref={box}>
      {width > 0 && (
        <svg width={width} height={height} role="img"
          aria-label={`遅れの分布。${columns.filter((c) => c.count).map((c) => `${c.from}〜${c.to} 秒 ${c.count} 文`).join("、")}`}>
          <line className="axis" x1={LEFT} x2={width - RIGHT} y1={bottom} y2={bottom} />
          {columns.map((c, i) => {
            const tall = (c.count / most) * (bottom - 24);
            const left = LEFT + slot * (i + 0.5) - bar / 2;
            const r = Math.min(4, tall);
            return (
              <g key={c.from}>
                {c.count > 0 && <path className="bar" d={`M${left} ${bottom}v${r - tall}q0 ${-r} ${r} ${-r}h${bar - 2 * r}q${r} 0 ${r} ${r}v${tall - r}z`} />}
                {c.count > 0 && <text x={left + bar / 2} y={bottom - tall - 6} textAnchor="middle">{c.count}</text>}
                <text x={LEFT + slot * i} y={height - 8} textAnchor="middle">{c.from}</text>
              </g>
            );
          })}
          <text x={width - RIGHT} y={height - 8} textAnchor="middle">{columns.at(-1)?.to}</text>
          <text x={12} y={height - 8}>秒</text>
        </svg>
      )}
    </div>
  );
}

export type BarRow = { name: string; value: number; more?: string };
/** 名前、棒、数の表。棒の長さは、いちばん大きい行に合わせる */
export function BarTable({ head, rows, show }: { head: string[]; rows: BarRow[]; show: (value: number) => string }) {
  const most = Math.max(...rows.map((r) => r.value)) || 1;
  return (
    <table className="bars">
      <thead><tr>{head.map((h, i) => <th key={h} scope="col" colSpan={i === 1 ? 2 : 1}>{h}</th>)}</tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.name}>
            <th scope="row">{r.name}</th>
            <td className="track"><div style={{ width: `${(Math.max(0, r.value) / most) * 100}%` }} /></td>
            <td>{show(r.value)}</td>
            {r.more !== undefined && <td>{r.more}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
