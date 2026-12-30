"""SQLite への記録（docs/architecture.md §5）。時刻はセッション開始からの ms。"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Config

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY, started_at TEXT, ended_at TEXT, source_kind TEXT, source_name TEXT,
  asr TEXT, llm TEXT, tts TEXT, settings_json TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS segments (
  id INTEGER PRIMARY KEY, session_id INTEGER, audio_start_ms INTEGER, audio_end_ms INTEGER, speech_end_ms INTEGER,
  cut_ms INTEGER, cut_reason TEXT, asr_start_ms INTEGER, asr_end_ms INTEGER, text TEXT, avg_logprob REAL,
  no_speech_prob REAL, dropped INTEGER DEFAULT 0, drop_reason TEXT);
CREATE TABLE IF NOT EXISTS utterances (
  id INTEGER PRIMARY KEY, session_id INTEGER, segment_ids TEXT, src_text TEXT, src_start_ms INTEGER, src_end_ms INTEGER,
  ready_ms INTEGER, llm_start_ms INTEGER, llm_first_token_ms INTEGER, llm_end_ms INTEGER, ja_text TEXT, mode TEXT,
  tts_start_ms INTEGER, tts_end_ms INTEGER, audio_sec REAL, speed REAL, level INTEGER,
  play_start_ms INTEGER, play_end_ms INTEGER, backlog_sec_at_enqueue REAL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS glossary (en TEXT PRIMARY KEY COLLATE NOCASE, ja TEXT NOT NULL, note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS translations (
  id INTEGER PRIMARY KEY, utterance_id INTEGER, model TEXT, think TEXT, mode TEXT, ja_text TEXT, created_at TEXT,
  UNIQUE (utterance_id, model, think, mode));
CREATE TABLE IF NOT EXISTS ratings (
  utterance_id INTEGER, translation_id INTEGER, score INTEGER, rated_at TEXT, PRIMARY KEY (utterance_id, translation_id));
CREATE TABLE IF NOT EXISTS heard (
  speaker_name TEXT, style_name TEXT, speed REAL, text TEXT, result TEXT, heard_at TEXT,
  PRIMARY KEY (speaker_name, style_name, speed, text));
CREATE INDEX IF NOT EXISTS segments_session ON segments(session_id);
CREATE INDEX IF NOT EXISTS utterances_session ON utterances(session_id);
"""


@dataclass
class SegmentRow:
    session_id: int
    audio_start_ms: float
    audio_end_ms: float
    speech_end_ms: float
    cut_ms: float
    cut_reason: str
    asr_start_ms: float | None = None
    asr_end_ms: float | None = None
    text: str = ""
    avg_logprob: float | None = None
    no_speech_prob: float | None = None
    dropped: int = 0
    drop_reason: str | None = None
    id: int | None = None


@dataclass
class Utterance:
    """訳して読み上げる1文。mode は full / summary / skipped / filler（相づち）/ untranslated / unspoken。"""

    session_id: int
    segment_ids: list[int] = field(default_factory=list)
    src_text: str = ""
    src_start_ms: float = 0
    src_end_ms: float = 0
    ready_ms: float = 0
    llm_start_ms: float | None = None
    llm_first_token_ms: float | None = None
    llm_end_ms: float | None = None
    ja_text: str = ""
    mode: str = "full"
    tts_start_ms: float | None = None
    tts_end_ms: float | None = None
    audio_sec: float | None = None
    speed: float | None = None
    level: int | None = None
    play_start_ms: float | None = None
    play_end_ms: float | None = None
    backlog_sec_at_enqueue: float | None = None
    id: int | None = None


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _columns(row: SegmentRow | Utterance) -> dict[str, Any]:
    out = asdict(row)
    for k, v in out.items():
        if k.endswith("_ms") and v is not None:
            out[k] = round(v)
        elif isinstance(v, list):
            out[k] = json.dumps(v)
    return out


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(SCHEMA)

    def _run(self, sql: str, args: Any = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, args)

    def _all(self, sql: str, args: Any = ()) -> list[sqlite3.Row]:
        """読み終わるまで、ほかのスレッドに割り込ませない（割り込まれると、途中で終わったように見える）。"""
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    @contextmanager
    def _together(self) -> Iterator[sqlite3.Connection]:
        """全部書くか、まったく書かないか。"""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def seed_glossary(self, terms: Iterable[dict[str, str]]) -> None:
        """初めてのときだけ、設定ファイルの例を入れる（あとで全部消しても、また入れたりしない）。"""
        with self._together() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] < 1:
                db.executemany("INSERT OR IGNORE INTO glossary(en, ja, note) VALUES (?,?,?)",
                               [(t["en"], t["ja"], t.get("note", "")) for t in terms])
                db.execute("PRAGMA user_version = 1")

    def glossary(self) -> list[dict[str, str]]:
        return [dict(r) for r in self._all("SELECT en, ja, note FROM glossary ORDER BY en")]

    def put_terms(self, terms: Iterable[dict[str, str]], instead_of: str = "") -> int:
        """足すか、同じ英語のものを書き換える。足した数を返す。instead_of は、英語を直す前の語。"""
        with self._together() as db:
            count = "SELECT COUNT(*) FROM glossary"
            if instead_of:
                db.execute("DELETE FROM glossary WHERE en=?", (instead_of,))
            before = db.execute(count).fetchone()[0]
            db.executemany("INSERT INTO glossary(en, ja, note) VALUES (:en,:ja,:note) "
                           "ON CONFLICT(en) DO UPDATE SET en=excluded.en, ja=excluded.ja, note=excluded.note", list(terms))
            return db.execute(count).fetchone()[0] - before

    def delete_term(self, en: str) -> None:
        self._run("DELETE FROM glossary WHERE en=?", (en,))

    def settings(self) -> dict[str, Any]:
        """画面で変えた設定（「llm.model」の形の名前と値）。"""
        return {r["key"]: json.loads(r["value"]) for r in self._all("SELECT * FROM settings")}

    def save_setting(self, key: str, value: Any) -> None:
        self._run("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(value, ensure_ascii=False)))

    def start_session(self, kind: str, name: str, settings: dict[str, Any], note: str = "") -> int:
        engines = [json.dumps({k: settings[s].get(k) for k in ("engine", "model", "speaker_name") if k in settings[s]},
                              ensure_ascii=False) for s in ("asr", "llm", "tts")]
        return self._run("INSERT INTO sessions(started_at, source_kind, source_name, asr, llm, tts, settings_json, note) "
                         "VALUES (?,?,?,?,?,?,?,?)",
                         (_now(), kind, name, *engines,
                          json.dumps(settings, ensure_ascii=False), note)).lastrowid

    def end_session(self, session_id: int) -> None:
        self._run("UPDATE sessions SET ended_at=? WHERE id=?",
                  (_now(), session_id))

    def save(self, row: SegmentRow | Utterance) -> None:
        """初めてなら足して id を付け、2回目からは上書きする。"""
        table = "segments" if isinstance(row, SegmentRow) else "utterances"
        cols = _columns(row)
        if row.id is None:
            del cols["id"]
            row.id = self._run(f"INSERT INTO {table}({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                               list(cols.values())).lastrowid
        else:
            key = cols.pop("id")
            self._run(f"UPDATE {table} SET {','.join(f'{c}=?' for c in cols)} WHERE id=?", [*cols.values(), key])

    def session(self, session_id: int | None = None) -> dict[str, Any] | None:
        """id を省くと、いちばん新しいもの。"""
        row = next(iter(self._all("SELECT * FROM sessions WHERE id=?" if session_id else "SELECT * FROM sessions ORDER BY id DESC LIMIT 1",
                        (session_id,) if session_id else ())), None)
        return dict(row) if row else None

    def sessions(self) -> list[dict[str, Any]]:
        """新しい順。sentences は相づちを除いた文の数、last_ms は最後の文が終わった時刻。"""
        return [dict(r) for r in self._all(
            "SELECT s.id, s.started_at, s.ended_at, s.source_name, s.note, COUNT(CASE WHEN u.mode<>'filler' THEN 1 END) sentences, "
            "MAX(MAX(u.src_end_ms, COALESCE(u.play_end_ms, 0))) last_ms "
            "FROM sessions s LEFT JOIN utterances u ON u.session_id=s.id GROUP BY s.id ORDER BY s.id DESC")]

    def lags_ms(self) -> dict[int, list[int]]:
        """セッションごとの、読み上げた文の遅れ。"""
        out: dict[int, list[int]] = {}
        for r in self._all("SELECT session_id, play_start_ms - src_end_ms lag FROM utterances WHERE play_start_ms IS NOT NULL"):
            out.setdefault(r["session_id"], []).append(r["lag"])
        return out

    def delete_session(self, session_id: int) -> None:
        with self._together() as db:
            for table in ("ratings", "translations"):  # 文の番号はまた使われるので、残すと別の文の点になる
                db.execute(f"DELETE FROM {table} WHERE utterance_id IN (SELECT id FROM utterances WHERE session_id=?)", (session_id,))
            for table, key in (("utterances", "session_id"), ("segments", "session_id"), ("sessions", "id")):
                db.execute(f"DELETE FROM {table} WHERE {key}=?", (session_id,))

    def segments(self, session_id: int) -> list[dict[str, Any]]:
        return [dict(r) for r in self._all("SELECT * FROM segments WHERE session_id=? ORDER BY id", (session_id,))]

    def utterances(self, session_id: int) -> list[dict[str, Any]]:
        """文ごとの全時刻。最後の区切りの cut_ms・asr_start_ms・asr_end_ms を足して返す。"""
        segments = {s["id"]: s for s in self.segments(session_id)}
        out = []
        for r in self._all("SELECT * FROM utterances WHERE session_id=? ORDER BY id", (session_id,)):
            row = dict(r) | {"segment_ids": json.loads(r["segment_ids"])}
            last = segments[row["segment_ids"][-1]]
            out.append(row | {k: last[k] for k in ("cut_ms", "asr_start_ms", "asr_end_ms")})
        return out

    def translations(self, session_id: int) -> list[dict[str, Any]]:
        """あとから訳し直したもの。"""
        return [dict(r) for r in self._all("SELECT t.* FROM translations t JOIN utterances u ON u.id=t.utterance_id "
                                           "WHERE u.session_id=? ORDER BY t.id", (session_id,))]

    def save_translation(self, utterance_id: int, model: str, think: str, mode: str, ja: str) -> None:
        """同じ設定で訳し直したら置き換える。言葉が変わったら、前に付けた点は消す。"""
        key = (utterance_id, model, think, mode)
        with self._together() as db:
            db.execute("DELETE FROM ratings WHERE utterance_id=? AND translation_id IN (SELECT id FROM translations "
                       "WHERE utterance_id=? AND model=? AND think=? AND mode=? AND ja_text<>?)", (utterance_id, *key, ja))
            db.execute("INSERT INTO translations(utterance_id, model, think, mode, ja_text, created_at) VALUES (?,?,?,?,?,?) "
                       "ON CONFLICT DO UPDATE SET ja_text=excluded.ja_text, created_at=excluded.created_at", (*key, ja, _now()))

    def ratings(self, session_id: int) -> dict[tuple[int, int], int]:
        """(文の番号, 訳の番号) ごとの点。訳の番号 0 は、動かしたときの訳。"""
        return {(r["utterance_id"], r["translation_id"]): r["score"] for r in self._all(
            "SELECT r.* FROM ratings r JOIN utterances u ON u.id=r.utterance_id WHERE u.session_id=?", (session_id,))}

    def rate(self, utterance_id: int, translation_ids: Iterable[int], score: int) -> None:
        with self._together() as db:
            db.executemany("INSERT OR REPLACE INTO ratings(utterance_id, translation_id, score, rated_at) VALUES (?,?,?,?)",
                           [(utterance_id, t, score, _now()) for t in translation_ids])

    def heard(self, speaker: str, style: str) -> dict[tuple[float, str], str]:
        """(速さ, 文) ごとの、聞き取れたか。"""
        return {(r["speed"], r["text"]): r["result"] for r in self._all(
            "SELECT * FROM heard WHERE speaker_name=? AND style_name=?", (speaker, style))}

    def save_heard(self, speaker: str, style: str, speed: float, text: str, result: str) -> None:
        self._run("INSERT OR REPLACE INTO heard(speaker_name, style_name, speed, text, result, heard_at) VALUES (?,?,?,?,?,?)",
                  (speaker, style, speed, text, result, _now()))

    def delete_heard(self, speaker: str, style: str) -> None:
        self._run("DELETE FROM heard WHERE speaker_name=? AND style_name=?", (speaker, style))

    def close(self) -> None:
        with self._lock:
            self._db.close()


def open_store(config: Config) -> Store:
    """データを開き、画面で編集した用語集を設定に重ねる。"""
    store = Store(config.data_dir / "livedub.sqlite")
    store.seed_glossary(config.data.get("glossary", []))
    config.data["glossary"] = store.glossary()
    return store
