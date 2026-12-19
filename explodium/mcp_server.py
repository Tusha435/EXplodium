"""EXplodium MCP server (stdio, no dependencies).

Gives Claude Code two tools:
  visualize_thinking — called once, right after the user's prompt, to draw the map
  update_step        — called as Claude starts / finishes each step of its plan
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from explodium import state as st  # noqa: E402

SERVER_INFO = {"name": "explodium", "version": "0.1.0"}

ITEM = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "description": "Short, plain-English heading (under 8 words)."},
        "detail": {"type": "string", "description": "One short sentence explaining it to someone new to coding agents."},
    },
    "required": ["label"],
}

TOOLS = [
    {
        "name": "visualize_thinking",
        "description": (
            "Draw a live mind map of how you understood the user's request, your plan, the tools you'll use, "
            "and what the user will probably want next. Call this ONCE per user prompt, before any other tool. "
            "Write for someone who has never used Claude Code: short labels, plain words, no jargon."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "3-6 word name for the task."},
                "thinking": {"type": "string", "description": "One sentence: what you are thinking right now."},
                "intent": {"type": "array", "items": ITEM, "description": "2-4 items: what the user wants, plus any assumption you're making."},
                "tools": {"type": "array", "items": ITEM, "description": "2-5 tools you expect to use and why (e.g. Grep, Read, Edit, Bash)."},
                "plan": {"type": "array", "items": ITEM, "description": "3-7 ordered steps you will take."},
                "predicted_next": {"type": "array", "items": ITEM, "description": "2-4 things the user will likely ask for after this is done."},
            },
            "required": ["title", "intent", "plan", "predicted_next"],
        },
    },
    {
        "name": "update_step",
        "description": (
            "Update the live mind map as you work. Call with status 'active' when you start a plan step and "
            "'done' when you finish it. Optionally say what you're thinking now. You may also add a step you "
            "didn't plan for by passing a new step number with a label."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "step": {"type": "integer", "description": "1-based step number from your plan."},
                "status": {"type": "string", "enum": ["active", "done", "failed", "skipped"]},
                "thinking": {"type": "string", "description": "Optional: one sentence on what you're thinking now."},
                "label": {"type": "string", "description": "Only when adding a new step."},
                "detail": {"type": "string"},
            },
            "required": ["step", "status"],
        },
    },
]


def _clean(items):
    out = []
    for it in items or []:
        if isinstance(it, str):
            it = {"label": it}
        if isinstance(it, dict) and it.get("label"):
            out.append({"label": str(it["label"]), "detail": str(it.get("detail", ""))})
    return out


def visualize_thinking(args: dict) -> str:
    with st.update() as s:
        s["title"] = args.get("title", "")
        s["intent"] = _clean(args.get("intent"))
        s["tools"] = _clean(args.get("tools"))
        s["plan"] = [dict(p, status="pending") for p in _clean(args.get("plan"))]
        s["next"] = _clean(args.get("predicted_next"))
        s["thinking"] = args.get("thinking") or "Plan ready — starting step 1."
        s["phase"] = "planned"
        n = len(s["plan"])
    port = os.environ.get("EXPLODIUM_PORT", "7777")
    return (
        f"Mind map drawn with {n} steps. The user can watch it live at http://localhost:{port}. "
        "Now do the work, calling update_step when you start and finish each step."
    )


def update_step(args: dict) -> str:
    step = int(args.get("step", 0))
    status = args.get("status", "active")
    with st.update() as s:
        plan = s.setdefault("plan", [])
        if step < 1:
            return "step must be 1 or higher"
        while len(plan) < step:
            plan.append({"label": args.get("label") or f"Step {len(plan) + 1}", "detail": args.get("detail", ""), "status": "pending"})
        if status == "active":
            for p in plan:  # only one step is active at a time
                if p.get("status") == "active":
                    p["status"] = "done"
        plan[step - 1]["status"] = status
        if args.get("label"):
            plan[step - 1]["label"] = args["label"]
        if args.get("detail"):
            plan[step - 1]["detail"] = args["detail"]
        if args.get("thinking"):
            s["thinking"] = args["thinking"]
        s["phase"] = "executing"
        if all(p.get("status") in ("done", "skipped") for p in plan):
            s["phase"] = "done"
    return f"Step {step} marked {status}."


HANDLERS = {"visualize_thinking": visualize_thinking, "update_step": update_step}


def handle(msg: dict):
    method = msg.get("method")
    mid = msg.get("id")
    if mid is None:  # notification, e.g. notifications/initialized
        return None
    if method == "initialize":
        version = (msg.get("params") or {}).get("protocolVersion", "2025-06-18")
        result = {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        params = msg.get("params") or {}
        fn = HANDLERS.get(params.get("name"))
        if not fn:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {params.get('name')}"}}
        try:
            text = fn(params.get("arguments") or {})
            result = {"content": [{"type": "text", "text": text}], "isError": False}
        except Exception as e:  # never crash the server; tell Claude instead
            result = {"content": [{"type": "text", "text": f"EXplodium error: {e}"}], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        reply = handle(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
