"""Turn the raw record into what the dashboard shows.

The core idea is the *anatomy of a step*. Claude Code runs a loop:

    your prompt -> API request -> model writes reasoning + tool calls
      -> permission check -> tool runs -> result goes back into the context
      -> next API request -> ... -> model answers with no tool call -> stop

For every tool call we rebuild that chain: the reasoning that came right
before it (the "why"), the API request that produced it, whether you were
asked for permission, how long it ran, what it touched, and how much it grew
the context for the next request.
"""
from __future__ import annotations

import json
import time
from collections import defaultdict


def _rows(con, sql, *args):
    return [dict(r) for r in con.execute(sql, args).fetchall()]


def _union_ms(spans):
    total, end = 0.0, None
    for s, e in sorted(spans):
        if e <= s:
            continue
        if end is None or s > end:
            total += e - s
            end = e
        elif e > end:
            total += e - end
            end = e
    return total * 1000


def sessions(con):
    return _rows(con, """SELECT s.*, (SELECT COUNT(*) FROM tools t WHERE t.session_id=s.id) AS tool_count,
                         (SELECT COUNT(*) FROM prompts p WHERE p.session_id=s.id) AS prompt_count,
                         (SELECT MAX(t_start) FROM prompts p WHERE p.session_id=s.id) AS last_prompt
                         FROM sessions s ORDER BY COALESCE(last_prompt, started) DESC LIMIT 50""")


def build(con, session_id=None):
    now = time.time()
    if not session_id:
        row = con.execute("""SELECT s.id FROM sessions s LEFT JOIN prompts p ON p.session_id=s.id
                             GROUP BY s.id ORDER BY MAX(COALESCE(p.t_start, s.started)) DESC LIMIT 1""").fetchone()
        if not row:
            return {"empty": True, "now": now, "sessions": []}
        session_id = row["id"]

    sess = dict(con.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone() or {"id": session_id})
    prompts = _rows(con, "SELECT * FROM prompts WHERE session_id=? ORDER BY t_start", session_id)
    tools = _rows(con, "SELECT * FROM tools WHERE session_id=? ORDER BY t_start", session_id)
    api = _rows(con, "SELECT * FROM api WHERE session_id=? ORDER BY t", session_id)
    msgs = _rows(con, "SELECT rowid AS rid, * FROM messages WHERE session_id=? ORDER BY rowid", session_id)
    notes = _rows(con, "SELECT * FROM notes WHERE session_id=? ORDER BY t", session_id)

    def prompt_of(t):
        idx = None
        for i, p in enumerate(prompts):
            if t is not None and t >= p["t_start"] - 0.5:
                idx = i
        return idx

    # ---- API calls: context size and the loop turn they belong to
    turn_counter = defaultdict(int)
    for a in api:
        a["context"] = (a.get("input_tokens") or 0) + (a.get("cache_read") or 0) + (a.get("cache_create") or 0)
        a["prompt"] = prompt_of(a["t"])
        a["failed"] = a.get("status") == "error"
        if not a.get("sidechain") and not a["failed"]:
            turn_counter[a["prompt"]] += 1
            a["turn"] = turn_counter[a["prompt"]]
    api_by_id = {a["request_id"]: a for a in api}
    main_api = [a for a in api if not a.get("sidechain") and not a["failed"]]

    # ---- the "why": reasoning written just before each tool call
    why, req_of_tool, buf, consumed = {}, {}, [], False
    for m in msgs:
        if m["kind"] in ("thinking", "text"):
            if consumed:
                buf, consumed = [], False
            buf.append({"kind": m["kind"], "text": m["text"]})
        elif m["kind"] == "tool_use" and m["tool_use_id"]:
            why[m["tool_use_id"]] = list(buf)
            req_of_tool[m["tool_use_id"]] = m["request_id"]
            consumed = True

    # ---- each tool call, exploded into its parts
    for t in tools:
        t["input"] = _json(t["input"])
        if isinstance(t["input"], str):  # too long when recorded, so the JSON was cut off
            t["input"] = {"truncated": t["input"]}
        t["hosts"] = _json(t["hosts"]) or []
        t["files"] = _json(t["files"]) or []
        t["prompt"] = prompt_of(t["t_start"])
        end = t["t_end"] or now
        span_ms = (end - t["t_start"]) * 1000
        t["span_ms"] = span_ms
        if t["asked_permission"] and t["exec_ms"] is not None:
            t["wait_ms"] = max(0.0, span_ms - t["exec_ms"])
        else:
            t["wait_ms"] = 0.0
        t["why"] = why.get(t["id"])
        rid = req_of_tool.get(t["id"])
        req = api_by_id.get(rid) if rid else None
        t["request"] = _pick(req, "request_id", "model", "duration_ms", "ttft_ms", "output_tokens", "context", "turn", "cost_usd")
        resp = t.get("response") or ""
        t["result_chars"] = len(resp)
        t["result_tokens_est"] = round(len(resp) / 4)
        nxt = next((a for a in main_api if a["t"] >= (t["t_end"] or now) - 0.05), None)
        if req and nxt and nxt["request_id"] != req["request_id"]:
            t["context_growth"] = nxt["context"] - req["context"]
        else:
            t["context_growth"] = None
        t["response"] = resp[:4000] if resp else None

    # ---- time accounting, per prompt and live
    timing = []
    for i, p in enumerate(prompts):
        end = p["t_end"] or now
        ptools = [t for t in tools if t["prompt"] == i and not t.get("agent_id")]
        exec_spans, wait_ms = [], 0.0
        for t in ptools:
            s, e = t["t_start"], t["t_end"] or now
            if t["wait_ms"]:
                wait_ms += t["wait_ms"]
                e = max(s, e - t["wait_ms"] / 1000)
            exec_spans.append((s, e))
        tools_ms = _union_ms(exec_spans)
        total_ms = (end - p["t_start"]) * 1000
        papi = [a for a in main_api if a["prompt"] == i]
        timing.append({
            "prompt": i, "total_ms": total_ms, "tools_ms": tools_ms, "wait_ms": wait_ms,
            "model_ms": max(0.0, total_ms - tools_ms - wait_ms),
            "api_ms": sum(a.get("duration_ms") or 0 for a in papi),
            "ttft_ms": [a.get("ttft_ms") for a in papi if a.get("ttft_ms")],
            "api_calls": len(papi), "tool_calls": len(ptools),
            "live": p["t_end"] is None,
        })

    live = {"state": "idle", "since": None}
    if prompts and prompts[-1]["t_end"] is None:
        running = [t for t in tools if t["status"] in ("running", "waiting")]
        if any(t["status"] == "waiting" for t in running):
            live = {"state": "waiting", "since": max(t["t_start"] for t in running)}
        elif running:
            live = {"state": "tools", "since": min(t["t_start"] for t in running),
                    "tool": running[-1]["name"], "explain": running[-1]["explain"]}
        else:
            last = max([prompts[-1]["t_start"]] + [t["t_end"] for t in tools if t["t_end"]])
            live = {"state": "model", "since": last}

    # ---- parts list, network map, files, totals
    parts = defaultdict(lambda: {"count": 0, "ok": 0, "failed": 0, "ms": 0.0, "kind": "other"})
    for t in tools:
        p = parts[t["name"]]
        p["count"] += 1
        p["kind"] = t["kind"]
        p["ms"] += t["exec_ms"] if t["exec_ms"] is not None else t["span_ms"]
        if t["status"] == "failed":
            p["failed"] += 1
        elif t["status"] == "ok":
            p["ok"] += 1
    parts_list = sorted(({"name": k, **v} for k, v in parts.items()), key=lambda x: -x["count"])

    hosts = defaultdict(lambda: {"calls": 0, "why": set(), "tools": set(), "ms": 0.0, "errors": 0})
    for a in api:
        h = hosts["api.anthropic.com"]
        h["calls"] += 1
        h["why"].add("each step of the loop is one request to the model")
        h["tools"].add("Claude Code")
        h["ms"] += a.get("duration_ms") or 0
        h["errors"] += 1 if a.get("status") == "error" else 0
    for t in tools:
        for target in t["hosts"]:
            h = hosts[target["host"]]
            h["calls"] += 1
            h["why"].add(target["why"])
            h["tools"].add(t["name"])
            h["ms"] += t["exec_ms"] or t["span_ms"]
            h["errors"] += 1 if t["status"] == "failed" else 0
    hosts_list = sorted(({"host": k, **{**v, "why": sorted(v["why"]), "tools": sorted(v["tools"])}}
                         for k, v in hosts.items()), key=lambda x: -x["calls"])

    files = defaultdict(lambda: {"actions": [], "steps": []})
    for t in tools:
        for f in t["files"]:
            files[f["path"]]["actions"].append(f["action"])
            files[f["path"]]["steps"].append(t["seq"])
    files_list = [{"path": k, **v} for k, v in files.items()]

    totals = {
        "tool_calls": len(tools),
        "failed": sum(1 for t in tools if t["status"] == "failed"),
        "api_calls": len(api),
        "input_tokens": sum(a.get("input_tokens") or 0 for a in api),
        "output_tokens": sum(a.get("output_tokens") or 0 for a in api),
        "cache_read": sum(a.get("cache_read") or 0 for a in api),
        "cache_create": sum(a.get("cache_create") or 0 for a in api),
        "cost_usd": sum(a.get("cost_usd") or 0 for a in api) if any(a.get("cost_usd") for a in api) else None,
        "errors": sum(1 for n in notes if n["level"] == "error"),
        "has_telemetry": any(a.get("duration_ms") for a in api),
        "has_transcript": bool(msgs),
    }

    reasoning = [m for m in msgs if m["kind"] in ("thinking", "text") and not m["sidechain"]][-60:]
    for m in reasoning:
        m["prompt"] = prompt_of(m["t"])

    return {
        "now": now, "session": sess, "prompts": prompts, "timing": timing, "live": live,
        "tools": tools, "api": api, "notes": notes, "parts": parts_list, "hosts": hosts_list,
        "files": files_list, "totals": totals, "reasoning": reasoning,
    }


def _json(s):
    if s is None or not isinstance(s, str):
        return s
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return s


def _pick(d, *keys):
    return {k: d.get(k) for k in keys} if d else None
