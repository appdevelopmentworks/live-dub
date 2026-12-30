import assert from "node:assert/strict";
import { test } from "node:test";
import { EMPTY, nowShowing, reduce } from "./subtitles.ts";

const source = (id) => ({ type: "source", id, text: `EN ${id}`, start_ms: id * 1000, filler: false });
const translation = (id, mode = "full") => ({ type: "translation", id, text: mode === "untranslated" ? "" : `訳 ${id}`, mode });
const speaking = (id, event) => ({ type: "speaking", event, id, speed: 1.25 });
const play = (...events) => [{ type: "session", state: "preparing" }, { type: "session", state: "running" }, ...events].reduce(reduce, EMPTY);
const shown = (...events) => nowShowing(play(...events))?.id ?? null;

const heard = [source(1), translation(1), source(2), translation(2), source(3), translation(3)];

test("読み始めるまでは何も出さない", () => {
  assert.equal(shown(source(1), translation(1)), null);
});

test("いま読んでいる文を出し、読み終わっても次の文までは残す", () => {
  assert.equal(shown(...heard, speaking(1, "start")), 1);
  assert.equal(shown(...heard, speaking(1, "start"), speaking(1, "end")), 1);
  assert.equal(shown(...heard, speaking(1, "start"), speaking(1, "end"), speaking(2, "start")), 2);
});

test("飛ばした文は出さない", () => {
  assert.equal(shown(...heard, speaking(1, "start"), speaking(1, "end"), speaking(2, "skipped")), 1);
});

test("読み上げを止めている間は、最新の訳を出す", () => {
  const paused = [...heard, speaking(1, "start"), { type: "paused", paused: true }];
  assert.equal(shown(...paused), 3);
  assert.equal(shown(...paused, source(4)), 3); // まだ訳がない
  assert.equal(shown(...paused, { type: "paused", paused: false }), 1);
});

test("AivisSpeech が落ちて読めなかった文も、字幕には出す", () => {
  assert.equal(shown(...heard, speaking(1, "unspoken")), 1);
});

test("訳せなかった文は、何も読んでいなければ英語を出す", () => {
  assert.equal(shown(source(1), translation(1, "untranslated")), 1);
  assert.equal(shown(...heard, speaking(1, "start"), source(4), translation(4, "untranslated")), 1);
});

test("新しく始めると、前の字幕は消える", () => {
  const view = [{ type: "session", state: "stopped" }, { type: "session", state: "preparing" }].reduce(reduce, play(...heard, speaking(1, "start")));
  assert.equal(nowShowing(view), null);
});
