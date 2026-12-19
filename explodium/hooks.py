"""One entry point for every Claude Code hook event.

    python3 hooks.py            (reads the event JSON on stdin)

Claude Code runs this once per event. It records the event and exits fast.
It never prints, never blocks, and never fails Claude's turn: every error is
logged to the notes table and the script still exits 0.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from explodium import db  # noqa: E402
from explodium.explain import explain, files_touched, network_targets, tool_kind  # noqa: E402


def _session(con, d, now):
    sid = d.get("session_id") or "unknown"
    con.execute(
        "INSERT INTO sessions(id, cwd, transcript_path, started) VALUES (?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET transcript_path=COALESCE(excluded.transcript_path, transcript_path), "
        "cwd=COALESCE(excluded.cwd, cwd)",
        (sid, d.get("cwd"), d.get("transcript_path"), now),
    )
    return sid


def _git_branch(cwd):
    try:
        r = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd or None,
                           capture_output=True, text=True, timeout=1)
        return r.stdout.strip() or None
    except Exception:
        return None


def _response_failed(resp):
    if isinstance(resp, dict):
        if resp.get("is_error") or resp.get("isError") or resp.get("interrupted"):
            return True
        for k in ("exit_code", "exitCode", "returncode"):
            if isinstance(resp.get(k), int) and resp[k] != 0:
                return True
    return False


def _tool_id(d, now):
    return d.get("tool_use_id") or f"{d.get('tool_name')}-{now:.6f}"


def _find_open_tool(con, sid, d):
    """Match a post/failure event to its pre event."""
    if d.get("tool_use_id"):
        return d["tool_use_id"]
    row = con.execute(
        "SELECT id FROM tools WHERE session_id=? AND name=? AND status IN ('running','waiting') "
        "ORDER BY t_start DESC LIMIT 1", (sid, d.get("tool_name"))).fetchone()
    return row["id"] if row else None


def handle(con, d, now):
    ev = d.get("hook_event_name", "")
    sid = _session(con, d, now)
    if d.get("cwd"):
        os.environ.setdefault("CLAUDE_PROJECT_DIR", d["cwd"])
    con.execute("INSERT INTO raw(session_id, t, source, name, payload) VALUES (?,?,?,?,?)",
                (sid, now, "hook", ev, db.clip(d, 20000)))

    if ev == "SessionStart":
        con.execute("UPDATE sessions SET source=?, git_branch=?, model=COALESCE(?, model) WHERE id=?",
                    (d.get("source"), _git_branch(d.get("cwd")), d.get("model"), sid))
        if d.get("source") == "compact":
            db.note(con, sid, now, "info", "compaction",
                    "The conversation was compacted: older messages were summarised to free up context.")

    elif ev == "SessionEnd":
        con.execute("UPDATE sessions SET ended=?, end_reason=? WHERE id=?", (now, d.get("reason"), sid))
        con.execute("UPDATE prompts SET t_end=? WHERE session_id=? AND t_end IS NULL", (now, sid))

    elif ev == "UserPromptSubmit":
        con.execute("UPDATE prompts SET t_end=?, stop_reason='interrupted' WHERE session_id=? AND t_end IS NULL",
                    (now, sid))
        con.execute("INSERT INTO prompts(session_id, text, t_start) VALUES (?,?,?)",
                    (sid, db.clip(d.get("prompt", ""), 4000), now))

    elif ev == "PreToolUse":
        name = d.get("tool_name", "")
        inp = d.get("tool_input") or {}
        seq = con.execute("SELECT COUNT(*) FROM tools WHERE session_id=?", (sid,)).fetchone()[0] + 1
        con.execute(
            "INSERT OR IGNORE INTO tools(id, session_id, seq, name, kind, explain, input, t_start, status, agent_id, hosts, files) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (_tool_id(d, now), sid, seq, name, tool_kind(name), explain(name, inp), db.clip_input(inp), now, "running",
             d.get("agent_id"), json.dumps(network_targets(name, inp)), json.dumps(files_touched(name, inp))))

    elif ev == "PermissionRequest":
        tid = _find_open_tool(con, sid, d)
        if tid:
            con.execute("UPDATE tools SET asked_permission=1, status='waiting' WHERE id=?", (tid,))
        db.note(con, sid, now, "wait", "permission",
                f"Claude asked for your permission to use {d.get('tool_name')}. It waits until you answer.", tid)

    elif ev in ("PostToolUse", "PostToolUseFailure"):
        tid = _find_open_tool(con, sid, d)
        resp = d.get("tool_response")
        err = d.get("error")
        failed = ev == "PostToolUseFailure" or _response_failed(resp)
        if isinstance(resp, dict) and resp.get("stderr") and failed and not err:
            err = resp.get("stderr")
        if tid:
            con.execute("UPDATE tools SET t_end=?, status=?, response=?, error=? WHERE id=?",
                        (now, "failed" if failed else "ok", db.clip(resp), db.clip(err, 3000), tid))
        if failed:
            db.note(con, sid, now, "error", "tool_failed",
                    f"{d.get('tool_name')} failed: {db.clip(err or 'no error text', 300)}", tid)

    elif ev == "PermissionDenied":
        tid = _find_open_tool(con, sid, d)
        if tid:
            con.execute("UPDATE tools SET t_end=?, status='denied' WHERE id=?", (now, tid))
        db.note(con, sid, now, "warn", "denied", f"Use of {d.get('tool_name')} was denied.", tid)

    elif ev == "Notification":
        kind = d.get("notification_type") or "notification"
        if "permission" in kind or "permission" in (d.get("message") or "").lower():
            recent = con.execute("SELECT 1 FROM notes WHERE session_id=? AND kind='permission' AND t>?",
                                 (sid, now - 5)).fetchone()
            if recent:
                return  # already recorded by PermissionRequest
            row = con.execute("SELECT id FROM tools WHERE session_id=? AND status='running' ORDER BY t_start DESC LIMIT 1",
                              (sid,)).fetchone()
            if row:
                con.execute("UPDATE tools SET asked_permission=1, status='waiting' WHERE id=?", (row["id"],))
            db.note(con, sid, now, "wait", "permission", d.get("message") or "Claude is waiting for your permission.",
                    row["id"] if row else None)
            return
        db.note(con, sid, now, "wait" if "permission" in kind or "idle" in kind else "info", kind,
                d.get("message", "Claude Code sent a notification."))

    elif ev in ("Stop", "StopFailure"):
        con.execute("UPDATE prompts SET t_end=?, stop_reason=? WHERE id=(SELECT MAX(id) FROM prompts WHERE session_id=?)",
                    (now, "failed" if ev == "StopFailure" else "finished", sid))
        con.execute("UPDATE tools SET status='ok', t_end=? WHERE session_id=? AND status IN ('running','waiting')",
                    (now, sid))
        if ev == "StopFailure":
            db.note(con, sid, now, "error", "stop_failure", f"The turn ended with an error: {db.clip(d.get('error'), 300)}")

    elif ev in ("SubagentStart", "SubagentStop"):
        verb = "started" if ev == "SubagentStart" else "finished"
        db.note(con, sid, now, "info", "subagent",
                f"A helper agent ({d.get('agent_type') or 'subagent'}) {verb}. It runs its own loop with its own context.",
                d.get("agent_id"))

    elif ev == "PreCompact":
        db.note(con, sid, now, "info", "compaction",
                f"Context is being compacted ({d.get('trigger', 'auto')}): older turns get summarised to make room.")


def main():
    if os.environ.get("EXPLODIUM_OFF") == "1":
        return
    now = float(os.environ.get("EXPLODIUM_NOW") or time.time())  # EXPLODIUM_NOW is for replays and tests
    try:
        d = json.load(sys.stdin.buffer)  # bytes: Claude Code sends UTF-8, Windows text stdin is cp1252
    except Exception:
        return
    try:
        con = db.connect()
        with con:
            con.execute("BEGIN IMMEDIATE")
            handle(con, d, now)
    except Exception as e:
        try:
            con = db.connect()
            db.note(con, d.get("session_id"), now, "error", "hook_error",
                    f"EXplodium's {d.get('hook_event_name')} hook failed: {e!r}")
        except Exception:
            pass


if __name__ == "__main__":
    main()
    sys.exit(0)
