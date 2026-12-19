"""Shared state for one Claude Code session: the mind map plus the live event feed.

Hooks and the MCP server run as separate processes, so every change goes
through `update()`, which holds a file lock while it reads, edits and writes.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import pathlib
import time

MAX_EVENTS = 60


def base_dir() -> pathlib.Path:
    d = os.environ.get("EXPLODIUM_DIR")
    if not d:
        root = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
        d = os.path.join(root, ".explodium")
    p = pathlib.Path(d)
    p.mkdir(parents=True, exist_ok=True)
    (p / "history").mkdir(exist_ok=True)
    return p


def empty_state(prompt: str = "", session: str = "") -> dict:
    return {
        "session": session,
        "prompt": prompt,
        "title": "",
        "phase": "thinking",  # thinking -> planned -> executing -> done
        "thinking": "Reading your prompt and working out what you mean…",
        "started": time.time(),
        "updated": time.time(),
        "intent": [],   # how Claude understood the request
        "tools": [],    # tools it expects to reach for
        "plan": [],     # ordered steps with status
        "next": [],     # what the user will likely want afterwards
        "events": [],   # every tool call, explained in plain English
    }


def _read(path: pathlib.Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return empty_state()


def _write_atomic(path: pathlib.Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def load() -> dict:
    return _read(base_dir() / "state.json")


@contextlib.contextmanager
def update():
    """Lock, yield the state for editing, then save it and redraw the map."""
    d = base_dir()
    with open(d / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = _read(d / "state.json")
        yield state
        state["updated"] = time.time()
        state["events"] = state.get("events", [])[-MAX_EVENTS:]
        _write_atomic(d / "state.json", json.dumps(state, indent=2))
        render_to_disk(state, d)


def render_to_disk(state: dict, d: pathlib.Path | None = None) -> pathlib.Path:
    from .render import render_svg

    d = d or base_dir()
    svg = render_svg(state)
    out = d / "latest.svg"
    _write_atomic(out, svg)
    return out


def snapshot(state: dict) -> pathlib.Path:
    """Keep a copy of each finished map so a session can be replayed later."""
    d = base_dir()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(state.get("started", time.time())))
    out = d / "history" / f"{stamp}.svg"
    from .render import render_svg

    out.write_text(render_svg(state))
    return out


def log_event(state: dict, event: dict) -> None:
    state.setdefault("events", []).append(event)
    with open(base_dir() / "events.jsonl", "a") as f:
        f.write(json.dumps(event) + "\n")
