"""Connect EXplodium to a project's Claude Code setup.

    python3 install.py /path/to/your/project [--compat] [--tool-details] [--port 7777]
    python3 install.py /path/to/your/project --uninstall

Writes into <project>/.claude/settings.json (merging with what's there):
  - one hook command for every Claude Code event, so each step is recorded
  - telemetry settings that send Claude Code's own timing data
    (API latency, time to first token, retries, cost) to the dashboard
and adds .explodium/ to the project's .gitignore.

--compat        only register the long-standing hook events (for older Claude Code versions)
--tool-details  also send tool inputs through telemetry (they're already captured by hooks)
"""
import argparse
import json
import pathlib
import shlex
import sys

HERE = pathlib.Path(__file__).resolve().parent
HOOK = f"{shlex.quote(sys.executable or 'python3')} {shlex.quote(str(HERE / 'explodium' / 'hooks.py'))}"

TOOL_EVENTS = ["PreToolUse", "PermissionRequest", "PostToolUse", "PostToolUseFailure"]
OTHER_EVENTS = ["SessionStart", "SessionEnd", "UserPromptSubmit", "Notification", "Stop", "StopFailure",
                "SubagentStart", "SubagentStop", "PreCompact"]
COMPAT = {"PreToolUse", "PostToolUse", "UserPromptSubmit", "Notification", "Stop", "SubagentStop",
          "PreCompact", "SessionStart", "SessionEnd"}
ENV_KEYS = ["CLAUDE_CODE_ENABLE_TELEMETRY", "OTEL_LOGS_EXPORTER", "OTEL_EXPORTER_OTLP_PROTOCOL",
            "OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_LOGS_EXPORT_INTERVAL", "OTEL_LOG_TOOL_DETAILS"]


def _load(p):
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _strip(hooks):
    for event in list(hooks):
        kept = [e for e in hooks[event] if "explodium" not in json.dumps(e)]
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("--compat", action="store_true")
    ap.add_argument("--tool-details", action="store_true")
    ap.add_argument("--port", type=int, default=7777)
    ap.add_argument("--uninstall", action="store_true")
    a = ap.parse_args()

    project = pathlib.Path(a.project).expanduser().resolve()
    if not project.is_dir():
        sys.exit(f"Not a folder: {project}")
    path = project / ".claude" / "settings.json"
    path.parent.mkdir(exist_ok=True)
    settings = _load(path)
    hooks = settings.setdefault("hooks", {})
    _strip(hooks)
    env = settings.setdefault("env", {})
    if env.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").startswith("http://127.0.0.1"):
        for k in ENV_KEYS:
            env.pop(k, None)

    if a.uninstall:
        if not hooks:
            settings.pop("hooks")
        if not env:
            settings.pop("env")
        path.write_text(json.dumps(settings, indent=2) + "\n")
        print(f"EXplodium removed from {project}. Your record in .explodium/ is kept.")
        return

    for event in TOOL_EVENTS + OTHER_EVENTS:
        if a.compat and event not in COMPAT:
            continue
        entry = {"hooks": [{"type": "command", "command": HOOK, "timeout": 5}]}
        if event in TOOL_EVENTS:
            entry["matcher"] = "*"
        hooks.setdefault(event, []).append(entry)

    env.update({
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "http/json",
        "OTEL_EXPORTER_OTLP_ENDPOINT": f"http://127.0.0.1:{a.port}",
        "OTEL_LOGS_EXPORT_INTERVAL": "1000",
    })
    if a.tool_details:
        env["OTEL_LOG_TOOL_DETAILS"] = "1"
    path.write_text(json.dumps(settings, indent=2) + "\n")

    gi = project / ".gitignore"
    lines = gi.read_text().splitlines() if gi.exists() else []
    if ".explodium/" not in lines:
        gi.write_text("\n".join(lines + [".explodium/"]) + "\n")

    server = shlex.quote(str(HERE / "explodium" / "server.py"))
    print(f"EXplodium is connected to {project}\n")
    print(f"  1. Start the dashboard:  cd {shlex.quote(str(project))} && {shlex.quote(sys.executable)} {server}")
    print(f"  2. In VS Code: Cmd/Ctrl+Shift+P -> 'Simple Browser: Show' -> http://localhost:{a.port}")
    print("  3. Run `claude` in the VS Code terminal and give it a task. Watch it explode.")


if __name__ == "__main__":
    main()
