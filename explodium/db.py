"""The permanent record. One SQLite file per project: .explodium/explodium.db

Hooks write to it (one short process per event), the dashboard server reads
it and also adds what it learns from the transcript and from telemetry.
WAL mode lets all of them work at the same time.
"""
from __future__ import annotations

import json
import os
import pathlib
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY, cwd TEXT, transcript_path TEXT, source TEXT,
  model TEXT, git_branch TEXT, started REAL, ended REAL, end_reason TEXT
);
CREATE TABLE IF NOT EXISTS prompts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, text TEXT,
  t_start REAL, t_end REAL, stop_reason TEXT
);
CREATE TABLE IF NOT EXISTS tools (
  id TEXT PRIMARY KEY, session_id TEXT, seq INTEGER, name TEXT, kind TEXT,
  explain TEXT, input TEXT, response TEXT, error TEXT,
  t_start REAL, t_end REAL, status TEXT, agent_id TEXT,
  asked_permission INTEGER DEFAULT 0, decision TEXT, decision_source TEXT,
  exec_ms REAL, hosts TEXT, files TEXT
);
CREATE TABLE IF NOT EXISTS api (
  request_id TEXT PRIMARY KEY, session_id TEXT, t REAL, model TEXT,
  input_tokens INTEGER, output_tokens INTEGER, cache_read INTEGER, cache_create INTEGER,
  duration_ms REAL, ttft_ms REAL, cost_usd REAL, status TEXT, error TEXT,
  status_code INTEGER, attempt INTEGER, sidechain INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
  uuid TEXT PRIMARY KEY, session_id TEXT, t REAL, request_id TEXT,
  kind TEXT, text TEXT, tool_use_id TEXT, sidechain INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, t REAL,
  level TEXT, kind TEXT, text TEXT, ref TEXT
);
CREATE TABLE IF NOT EXISTS raw (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, t REAL, source TEXT, name TEXT, payload TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS tools_session ON tools(session_id, t_start);
CREATE INDEX IF NOT EXISTS api_session ON api(session_id, t);
CREATE INDEX IF NOT EXISTS messages_session ON messages(session_id, t);
CREATE INDEX IF NOT EXISTS notes_session ON notes(session_id, t);
CREATE INDEX IF NOT EXISTS raw_session ON raw(session_id, t);
"""

MAX_TEXT = 6000


def data_dir() -> pathlib.Path:
    d = os.environ.get("EXPLODIUM_DIR")
    if not d:
        d = os.path.join(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd(), ".explodium")
    p = pathlib.Path(d)
    p.mkdir(parents=True, exist_ok=True)
    return p


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(data_dir() / "explodium.db", timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.executescript(SCHEMA)
    return con


def clip(value, n: int = MAX_TEXT) -> str | None:
    if value is None:
        return None
    s = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return s if len(s) <= n else s[:n] + f"\n… [{len(s) - n} more characters]"


def clip_input(inp) -> str | None:
    """Tool input as JSON. If it's too long, shorten its long values: cutting the JSON itself makes it unreadable."""
    s = json.dumps(inp, ensure_ascii=False, default=str)
    if len(s) > MAX_TEXT and isinstance(inp, dict):
        s = json.dumps({k: clip(v, 2000) if isinstance(v, str) else v for k, v in inp.items()}, ensure_ascii=False, default=str)
    return clip(s)


def note(con, session_id, t, level, kind, text, ref=None):
    con.execute(
        "INSERT INTO notes(session_id, t, level, kind, text, ref) VALUES (?,?,?,?,?,?)",
        (session_id, t, level, kind, text, ref),
    )
