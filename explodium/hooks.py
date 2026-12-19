"""Claude Code hook entry point.

    python3 hooks.py prompt   (UserPromptSubmit) reset the map, ask Claude to draw it first
    python3 hooks.py pre      (PreToolUse)       log the tool call as "in progress"
    python3 hooks.py post     (PostToolUse)      mark it done or failed
    python3 hooks.py stop     (Stop)             mark the session finished, save a snapshot

Hooks must never get in Claude's way, so every error is swallowed and we
always exit 0.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from explodium import state as st  # noqa: E402
from explodium.explain import explain  # noqa: E402

OWN_TOOLS = ("mcp__explodium__",)

INSTRUCTION = """[EXplodium is on] Before using any other tool for this request, call \
mcp__explodium__visualize_thinking once: a short title, how you understood the request, \
your step-by-step plan, the tools you expect to use, and 2-4 things the user will likely \
want next. Write every item in plain English for someone new to Claude Code. While you work, \
call mcp__explodium__update_step when you start (status "active") and finish (status "done") \
each step. If the request needs no tools at all (a quick question), skip the map."""


def _failed(resp) -> bool:
    if isinstance(resp, dict):
        if resp.get("is_error") or resp.get("isError") or resp.get("error") or resp.get("interrupted"):
            return True
        for k in ("exit_code", "exitCode", "returncode"):
            if isinstance(resp.get(k), int) and resp[k] != 0:
                return True
    return False


def on_prompt(data):
    with st.update() as s:
        if s.get("prompt") and s.get("events"):
            st.snapshot(s)  # keep the previous prompt's map before we reset
        s.clear()
        s.update(st.empty_state(data.get("prompt", ""), data.get("session_id", "")))
    if os.environ.get("EXPLODIUM_QUIET") != "1":
        print(INSTRUCTION)  # UserPromptSubmit stdout is added to Claude's context


def on_pre(data):
    tool = data.get("tool_name", "")
    if tool.startswith(OWN_TOOLS):
        return
    with st.update() as s:
        st.log_event(s, {
            "t": time.time(),
            "id": data.get("tool_use_id"),
            "tool": tool,
            "text": explain(tool, data.get("tool_input")),
            "status": "running",
        })
        if s.get("phase") == "thinking":
            s["phase"] = "executing"
            s["thinking"] = "Started working before drawing a plan."
        plan = s.get("plan") or []
        if plan and not any(p.get("status") == "active" for p in plan):
            first = next((p for p in plan if p.get("status") == "pending"), None)
            if first:
                first["status"] = "active"
                s["phase"] = "executing"


def on_post(data):
    tool = data.get("tool_name", "")
    if tool.startswith(OWN_TOOLS):
        return
    status = "failed" if _failed(data.get("tool_response")) else "ok"
    with st.update() as s:
        tid = data.get("tool_use_id")
        for ev in reversed(s.get("events", [])):
            if ev.get("status") != "running":
                continue
            if (tid and ev.get("id") == tid) or (not tid and ev.get("tool") == tool):
                ev["status"] = status
                break


def on_stop(data):
    with st.update() as s:
        s["phase"] = "done"
        s["thinking"] = "Finished. Waiting for your next prompt."
        for ev in s.get("events", []):
            if ev.get("status") == "running":
                ev["status"] = "ok"
        for p in s.get("plan", []):
            if p.get("status") == "active":
                p["status"] = "done"
        st.snapshot(s)


def main():
    if os.environ.get("EXPLODIUM_OFF") == "1":
        return
    event = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        data = json.load(sys.stdin)
    except Exception:
        data = {}
    try:
        {"prompt": on_prompt, "pre": on_pre, "post": on_post, "stop": on_stop}.get(event, lambda d: None)(data)
    except Exception as e:  # log, never block Claude
        try:
            with open(st.base_dir() / "errors.log", "a") as f:
                f.write(f"{time.ctime()} {event}: {e!r}\n")
        except Exception:
            pass


if __name__ == "__main__":
    main()
    sys.exit(0)
