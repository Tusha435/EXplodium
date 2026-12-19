"""Read Claude Code's own session transcript (a .jsonl file) incrementally.

The hooks tell us *when* things happened. The transcript tells us *why*:
the reasoning and text Claude wrote before each tool call, which API
request produced it, and how many tokens that request used.

Each assistant API response can span several lines that share one
`requestId` (one line per content block), each repeating the usage numbers,
so usage is merged per request.
"""
from __future__ import annotations

import datetime as dt
import json
import os


def _ts(s):
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _upsert_api(con, sid, rid, t, model, usage, sidechain):
    u = usage or {}
    con.execute(
        """INSERT INTO api(request_id, session_id, t, model, input_tokens, output_tokens, cache_read, cache_create, status, sidechain)
           VALUES (?,?,?,?,?,?,?,?, 'ok', ?)
           ON CONFLICT(request_id) DO UPDATE SET
             session_id=COALESCE(api.session_id, excluded.session_id),
             t=CASE WHEN api.duration_ms IS NOT NULL THEN api.t ELSE MIN(COALESCE(api.t, excluded.t), excluded.t) END,
             model=COALESCE(api.model, excluded.model),
             input_tokens=MAX(COALESCE(api.input_tokens,0), excluded.input_tokens),
             output_tokens=MAX(COALESCE(api.output_tokens,0), excluded.output_tokens),
             cache_read=MAX(COALESCE(api.cache_read,0), excluded.cache_read),
             cache_create=MAX(COALESCE(api.cache_create,0), excluded.cache_create)""",
        (rid, sid, t, model, u.get("input_tokens") or 0, u.get("output_tokens") or 0,
         u.get("cache_read_input_tokens") or 0, u.get("cache_creation_input_tokens") or 0, 1 if sidechain else 0),
    )


def ingest_line(con, sid, entry):
    kind = entry.get("type")
    t = _ts(entry.get("timestamp"))
    uuid = entry.get("uuid")
    side = bool(entry.get("isSidechain"))
    msg = entry.get("message") or {}

    if kind == "assistant":
        rid = entry.get("requestId") or msg.get("id") or uuid
        model = msg.get("model")
        if model and model != "<synthetic>":
            _upsert_api(con, sid, rid, t, model, msg.get("usage"), side)
            con.execute("UPDATE sessions SET model=? WHERE id=?", (model, sid))
        content = msg.get("content") or []
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        for i, block in enumerate(content):
            bt = block.get("type")
            if bt == "thinking":
                text, tid = block.get("thinking") or "", None
            elif bt == "redacted_thinking":
                text, tid = "", None
                bt = "thinking"
            elif bt == "text":
                text, tid = block.get("text") or "", None
            elif bt == "tool_use":
                text, tid = block.get("name") or "", block.get("id")
            else:
                continue
            con.execute(
                "INSERT OR IGNORE INTO messages(uuid, session_id, t, request_id, kind, text, tool_use_id, sidechain) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (f"{uuid}:{i}", sid, t, rid, bt, text[:8000], tid, 1 if side else 0),
            )
    elif kind == "system":
        sub = entry.get("subtype") or ""
        if "compact" in sub:
            con.execute("INSERT INTO notes(session_id, t, level, kind, text) VALUES (?,?,?,?,?)",
                        (sid, t, "info", "compaction", "Context was compacted: the conversation so far was summarised."))
        elif entry.get("level") == "error" or "error" in sub:
            con.execute("INSERT INTO notes(session_id, t, level, kind, text) VALUES (?,?,?,?,?)",
                        (sid, t, "error", "system", str(entry.get("content") or sub)[:500]))


def ingest(con, sid, path):
    """Read new lines since last time. Returns number of lines read."""
    if not path or not os.path.exists(path):
        return 0
    key = f"offset:{path}"
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    offset = int(row["value"]) if row else 0
    size = os.path.getsize(path)
    if size < offset:  # file was rewritten
        offset = 0
    if size == offset:
        return 0
    n = 0
    with open(path, "rb") as f:
        f.seek(offset)
        chunk = f.read()
    last_nl = chunk.rfind(b"\n")
    if last_nl < 0:
        return 0  # wait for a complete line
    complete = chunk[: last_nl + 1]
    con.execute("BEGIN IMMEDIATE")
    try:
        for raw in complete.splitlines():
            if not raw.strip():
                continue
            try:
                ingest_line(con, sid, json.loads(raw))
                n += 1
            except (json.JSONDecodeError, AttributeError, TypeError):
                continue
        con.execute("INSERT INTO meta(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, str(offset + len(complete))))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return n
