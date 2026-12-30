/** 0 から max を含む所まで、切りのよい間隔の目盛り。steps を渡すと、その中から選ぶ（時間など） */
export function ticks(max: number, count: number, steps?: number[]): number[] {
  if (max <= 0) return [0, 1];
  let step: number;
  if (steps) {
    step = steps.find((s) => max / s <= count) ?? steps.at(-1) ?? 1;
    while (max / step > count) step *= 2;
  } else {
    const unit = 10 ** Math.floor(Math.log10(max / count));
    step = ([1, 2, 5].find((n) => max / (n * unit) <= count) ?? 10) * unit;
  }
  return Array.from({ length: Math.ceil(max / step - 1e-9) + 1 }, (_, i) => Number((i * step).toPrecision(12)));
}

export type Bin = { from: number; to: number; count: number };
/** 0 から始まる同じ幅の棒。most 本に収まる、いちばん細かい幅にする */
export function bins(values: number[], most: number): Bin[] {
  if (values.length === 0) return [];
  const max = Math.max(...values);
  let width = 0.5;
  while (Math.floor(max / width) + 1 > most) width *= 2;
  const out = Array.from({ length: Math.floor(max / width) + 1 }, (_, i) => ({ from: i * width, to: (i + 1) * width, count: 0 }));
  for (const v of values) out[Math.max(0, Math.floor(v / width))]!.count += 1;
  return out;
}

/** (x, y) にいちばん近い点の番号。点がなければ -1 */
export function nearest(points: { x: number; y: number }[], x: number, y: number): number {
  let best = -1;
  let least = Infinity;
  points.forEach((p, i) => {
    const d = (p.x - x) ** 2 + (p.y - y) ** 2;
    if (d < least) [best, least] = [i, d];
  });
  return best;
}
