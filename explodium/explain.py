"""Turn a raw Claude Code tool call into one plain-English sentence.

This is the "dissecting" layer: someone new to Claude Code sees
"Grep  pattern=def load" and has no idea what happened. Here it becomes
"Searching your code for 'def load' to find where it lives".
"""
from __future__ import annotations

import os
import re

BASH_HINTS = [
    (r"^git status", "checking which files have changed"),
    (r"^git diff", "looking at exactly what changed"),
    (r"^git (add|commit)", "saving the changes to git"),
    (r"^git (log|show)", "reading the project's history"),
    (r"^git (push|pull|fetch)", "syncing with the remote repository"),
    (r"(pytest|python -m unittest|npm (run )?test|jest|vitest|go test|cargo test)", "running the tests to see if things still work"),
    (r"^(pip|pip3|uv pip|poetry|npm|pnpm|yarn) (install|add)", "installing a package the code needs"),
    (r"^(ls|tree|find)\b", "looking around the folder structure"),
    (r"^(cat|head|tail|less|sed -n)\b", "printing part of a file"),
    (r"^(grep|rg|ag)\b", "searching text across files"),
    (r"^(mkdir|touch|cp|mv)\b", "creating or moving files"),
    (r"^rm\b", "deleting files"),
    (r"^(python|python3|node|deno|bun|go run|cargo run)\b", "running a script"),
    (r"^(npm run (build|dev)|vite|tsc|make|cargo build|go build)", "building the project"),
    (r"^(curl|wget|http)\b", "making a network request"),
    (r"^(docker|docker-compose|kubectl)\b", "working with containers"),
    (r"(ruff|flake8|eslint|prettier|black|mypy)", "checking code style and types"),
]


def _short(path: str | None) -> str:
    if not path:
        return "a file"
    root = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    try:
        rel = os.path.relpath(path, root)
        if not rel.startswith(".."):
            return rel
    except ValueError:
        pass
    return os.path.basename(path)


def _clip(s: str, n: int = 70) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def explain_bash(cmd: str) -> str:
    first = cmd.strip().split("&&")[0].strip()
    for pattern, meaning in BASH_HINTS:
        if re.search(pattern, first):
            return f"Running a command — {meaning}: `{_clip(first, 60)}`"
    return f"Running a shell command: `{_clip(first, 60)}`"


def explain(tool: str, inp: dict | None) -> str:
    inp = inp or {}
    t = tool or ""
    if t == "Read":
        return f"Reading {_short(inp.get('file_path'))} to understand what's in it"
    if t == "Write":
        return f"Creating {_short(inp.get('file_path'))} from scratch"
    if t in ("Edit", "MultiEdit"):
        return f"Changing part of {_short(inp.get('file_path'))}"
    if t == "NotebookEdit":
        return f"Editing a cell in the notebook {_short(inp.get('notebook_path'))}"
    if t == "Bash":
        return explain_bash(inp.get("command", ""))
    if t == "Grep":
        where = f" in {_short(inp.get('path'))}" if inp.get("path") else ""
        return f"Searching your code for “{_clip(inp.get('pattern', ''), 40)}”{where} to find where it lives"
    if t == "Glob":
        return f"Finding files that match {inp.get('pattern', '')}"
    if t == "LS":
        return f"Listing what's inside {_short(inp.get('path'))}"
    if t == "WebSearch":
        return f"Searching the web for “{_clip(inp.get('query', ''), 50)}”"
    if t == "WebFetch":
        return f"Opening a web page: {_clip(inp.get('url', ''), 60)}"
    if t in ("Task", "Agent"):
        return f"Handing a sub-task to a helper agent: {_clip(inp.get('description') or inp.get('prompt', ''), 60)}"
    if t == "TodoWrite":
        todos = inp.get("todos") or []
        return f"Updating its to-do list ({len(todos)} items)"
    if t == "ExitPlanMode":
        return "Showing you its plan and waiting for your OK"
    if t.startswith("mcp__"):
        parts = t.split("__")
        server = parts[1] if len(parts) > 1 else "an MCP"
        name = parts[2] if len(parts) > 2 else t
        return f"Calling the {name} tool from the {server} connector"
    return f"Using the {t} tool"




def tool_kind(tool: str) -> str:
    """Bucket tools so the timeline can colour them."""
    if tool in ("Read", "Grep", "Glob", "LS", "WebSearch", "WebFetch"):
        return "look"
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        return "change"
    if tool == "Bash":
        return "run"
    if tool in ("Task", "Agent"):
        return "delegate"
    if tool.startswith("mcp__"):
        return "mcp"
    if tool in ("WebSearch", "WebFetch"):
        return "web"
    return "other"


URL_RE = re.compile(r"https?://([A-Za-z0-9.-]+)")
NET_COMMANDS = [
    (r"\b(pip3?|uv pip|poetry) (install|add)\b", "pypi.org", "installing Python packages"),
    (r"\b(npm|pnpm|yarn|bun) (install|add|i)\b", "registry.npmjs.org", "installing JavaScript packages"),
    (r"\bgit (push|pull|fetch|clone)\b", "git remote", "talking to the git remote"),
    (r"\b(docker (pull|push)|docker-compose pull)\b", "container registry", "pulling or pushing images"),
    (r"\bcargo (install|add|build|fetch)\b", "crates.io", "fetching Rust crates"),
    (r"\bgo (get|mod download)\b", "proxy.golang.org", "fetching Go modules"),
    (r"\bgh \w+", "api.github.com", "calling the GitHub CLI"),
    (r"\bapt(-get)? install\b", "OS package mirror", "installing system packages"),
]


def network_targets(tool: str, inp: dict | None) -> list[dict]:
    """Which outside machines this tool call reaches, and why."""
    inp = inp or {}
    out = []
    if tool == "WebFetch" and inp.get("url"):
        m = URL_RE.search(inp["url"])
        out.append({"host": m.group(1) if m else inp["url"], "why": "fetching a web page"})
    elif tool == "WebSearch":
        out.append({"host": "web search (run by Anthropic)", "why": f"searching for “{_clip(inp.get('query', ''), 40)}”"})
    elif tool == "Bash":
        cmd = inp.get("command", "")
        for host in dict.fromkeys(URL_RE.findall(cmd)):
            out.append({"host": host, "why": "a URL in the command"})
        for pattern, host, why in NET_COMMANDS:
            if re.search(pattern, cmd):
                out.append({"host": host, "why": why})
        m = re.search(r"\bssh\s+(?:-\S+\s+)*([\w.@-]+)", cmd)
        if m:
            out.append({"host": m.group(1).split("@")[-1], "why": "opening an SSH session"})
    elif tool.startswith("mcp__"):
        server = tool.split("__")[1] if "__" in tool else tool
        out.append({"host": f"MCP server “{server}”", "why": "calling a connector tool"})
    return out


def files_touched(tool: str, inp: dict | None) -> list[dict]:
    inp = inp or {}
    path = inp.get("file_path") or inp.get("notebook_path")
    if not path:
        return []
    action = {"Read": "read", "Write": "created", "Edit": "edited", "MultiEdit": "edited", "NotebookEdit": "edited"}.get(tool)
    return [{"path": _short(path), "action": action}] if action else []
