"""A tiny OpenTelemetry (OTLP/HTTP JSON) receiver.

Claude Code can export telemetry events. The installer points that export at
the EXplodium server, which gives us what hooks and transcripts can't:
how long each API request really took on the network, time to first token,
retries, HTTP status codes, cost, and how long each tool executed
separately from the time spent waiting for your permission.
"""
from __future__ import annotations

import json
import time


def _value(v):
    if not isinstance(v, dict):
        return v
    for k in ("stringValue", "boolValue", "doubleValue"):
        if k in v:
            return v[k]
    if "intValue" in v:
        try:
            return int(v["intValue"])
        except (TypeError, ValueError):
            return v["intValue"]
    if "arrayValue" in v:
        return [_value(x) for x in v["arrayValue"].get("values", [])]
    if "kvlistValue" in v:
        return {x["key"]: _value(x.get("value")) for x in v["kvlistValue"].get("values", [])}
    return None


def _attrs(lst):
    return {a.get("key"): _value(a.get("value")) for a in (lst or [])}


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def records(payload: dict):
    """Yield (name, attributes, timestamp) for every log record."""
    for rl in payload.get("resourceLogs", []):
        res = _attrs((rl.get("resource") or {}).get("attributes"))
        for sl in rl.get("scopeLogs", []):
            for rec in sl.get("logRecords", []):
                a = dict(res)
                a.update(_attrs(rec.get("attributes")))
                name = a.get("event.name") or _value(rec.get("body")) or ""
                name = str(name).replace("claude_code.", "")
                ts = _num(rec.get("timeUnixNano"))
                t = ts / 1e9 if ts else time.time()
                yield name, a, t


def ingest_logs(con, payload: dict) -> int:
    n = 0
    con.execute("BEGIN IMMEDIATE")
    try:
        for name, a, t in records(payload):
            sid = a.get("session.id")
            n += 1
            con.execute("INSERT INTO raw(session_id, t, source, name, payload) VALUES (?,?,?,?,?)",
                        (sid, t, "otel", name, json.dumps(a, default=str)[:20000]))
            if name in ("api_request", "api_error"):
                rid = a.get("request_id") or a.get("client_request_id") or f"otel-{t}"
                status = "error" if name == "api_error" else (a.get("request_status") or "ok")
                con.execute(
                    """INSERT INTO api(request_id, session_id, t, model, input_tokens, output_tokens, cache_read,
                         cache_create, duration_ms, ttft_ms, cost_usd, status, error, status_code, attempt)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(request_id) DO UPDATE SET
                         t=excluded.t, duration_ms=excluded.duration_ms, ttft_ms=COALESCE(excluded.ttft_ms, api.ttft_ms),
                         cost_usd=COALESCE(excluded.cost_usd, api.cost_usd), status=excluded.status,
                         error=COALESCE(excluded.error, api.error), status_code=COALESCE(excluded.status_code, api.status_code),
                         attempt=COALESCE(excluded.attempt, api.attempt),
                         input_tokens=MAX(COALESCE(api.input_tokens,0), COALESCE(excluded.input_tokens,0)),
                         output_tokens=MAX(COALESCE(api.output_tokens,0), COALESCE(excluded.output_tokens,0)),
                         cache_read=MAX(COALESCE(api.cache_read,0), COALESCE(excluded.cache_read,0)),
                         cache_create=MAX(COALESCE(api.cache_create,0), COALESCE(excluded.cache_create,0)),
                         model=COALESCE(api.model, excluded.model), session_id=COALESCE(api.session_id, excluded.session_id)""",
                    (rid, sid, t - (_num(a.get("duration_ms")) or 0) / 1000, a.get("model"),
                     a.get("input_tokens"), a.get("output_tokens"), a.get("cache_read_tokens"),
                     a.get("cache_creation_tokens"), _num(a.get("duration_ms")), _num(a.get("ttft_ms")),
                     _num(a.get("cost_usd")), status, a.get("error"), a.get("status_code"), a.get("attempt")))
                if name == "api_error":
                    con.execute("INSERT INTO notes(session_id, t, level, kind, text, ref) VALUES (?,?,?,?,?,?)",
                                (sid, t, "error", "api_error",
                                 f"API request failed ({a.get('status_code') or 'no status'}): {a.get('error')}. "
                                 f"Attempt {a.get('attempt') or 1}; Claude Code retries automatically.", rid))
            elif name == "tool_result":
                tid = a.get("tool_use_id")
                if tid:
                    con.execute("UPDATE tools SET exec_ms=?, decision=?, decision_source=? WHERE id=?",
                                (_num(a.get("duration_ms")), a.get("decision_type"), a.get("decision_source"), tid))
            elif name == "tool_decision" and str(a.get("decision")).lower() in ("reject", "deny", "denied"):
                con.execute("INSERT INTO notes(session_id, t, level, kind, text) VALUES (?,?,?,?,?)",
                            (sid, t, "warn", "denied", f"{a.get('tool_name')} was rejected ({a.get('source')})."))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return n
