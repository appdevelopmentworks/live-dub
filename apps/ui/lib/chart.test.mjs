import assert from "node:assert/strict";
import { test } from "node:test";
import { bins, nearest, ticks } from "./chart.ts";

test("目盛りは、切りのよい数で、最大を含む所まで", () => {
  assert.deepEqual(ticks(6.9, 5), [0, 2, 4, 6, 8]);
  assert.deepEqual(ticks(0.9, 5), [0, 0.2, 0.4, 0.6, 0.8, 1]);
  assert.deepEqual(ticks(0, 5), [0, 1]);
});

test("時間の目盛りは、分で切りのよい間隔にする", () => {
  assert.deepEqual(ticks(855, 6, [10, 30, 60, 120, 180, 300, 600]), [0, 180, 360, 540, 720, 900]);
  assert.deepEqual(ticks(50, 6, [10, 30, 60]), [0, 10, 20, 30, 40, 50]);
  const long = ticks(36000, 6, [10, 600]); // 用意した間隔で足りなければ、倍にしていく
  assert.ok(long.length <= 7 && long.at(-1) >= 36000);
});

test("分布は、全部の文がどれか1つの棒に入る", () => {
  const got = bins([0.4, 0.5, 0.99, 2, 6.89], 14);
  assert.deepEqual(got.map((b) => b.count), [1, 2, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 1]);
  assert.deepEqual([got[1].from, got[1].to], [0.5, 1]);
  const long = bins([1, 40], 14);
  assert.ok(long.length <= 14 && long.reduce((n, b) => n + b.count, 0) === 2);
  assert.deepEqual(bins([], 14), []);
});

test("ポインターに、いちばん近い点を選ぶ", () => {
  const points = [{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 10, y: 30 }];
  assert.equal(nearest(points, 9, 28), 2);
  assert.equal(nearest(points, 6, 1), 1);
  assert.equal(nearest([], 0, 0), -1);
});
