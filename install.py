"""Add EXplodium to a project's Claude Code setup.

    python3 install.py /path/to/your/project

Writes (merging with anything already there):
  <project>/.mcp.json              -> registers the explodium MCP server
  <project>/.claude/settings.json  -> registers the four hooks
and adds .explodium/ to the project's .gitignore.
"""
import json
import pathlib
import shlex
import sys

HERE = pathlib.Path(__file__).resolve().parent
PY = shlex.quote(sys.executable or "python3")
HOOKS = shlex.quote(str(HERE / "explodium" / "hooks.py"))
SERVER = str(HERE / "explodium" / "mcp_server.py")


def _load(p: pathlib.Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _hook(cmd, matcher=None):
    entry = {"hooks": [{"type": "command", "command": cmd, "timeout": 10}]}
    if matcher is not None:
        entry["matcher"] = matcher
    return entry


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    project = pathlib.Path(sys.argv[1]).expanduser().resolve()
    if not project.is_dir():
        sys.exit(f"Not a folder: {project}")

    mcp_path = project / ".mcp.json"
    mcp = _load(mcp_path)
    mcp.setdefault("mcpServers", {})["explodium"] = {"command": sys.executable or "python3", "args": [SERVER]}
    mcp_path.write_text(json.dumps(mcp, indent=2) + "\n")

    settings_path = project / ".claude" / "settings.json"
    settings_path.parent.mkdir(exist_ok=True)
    settings = _load(settings_path)
    hooks = settings.setdefault("hooks", {})
    wanted = {
        "UserPromptSubmit": _hook(f"{PY} {HOOKS} prompt"),
        "PreToolUse": _hook(f"{PY} {HOOKS} pre", "*"),
        "PostToolUse": _hook(f"{PY} {HOOKS} post", "*"),
        "Stop": _hook(f"{PY} {HOOKS} stop"),
    }
    for event, entry in wanted.items():
        current = [e for e in hooks.get(event, []) if "explodium" not in json.dumps(e)]
        hooks[event] = current + [entry]
    settings_path.write_text(json.dumps(settings, indent=2) + "\n")

    gi = project / ".gitignore"
    lines = gi.read_text().splitlines() if gi.exists() else []
    if ".explodium/" not in lines:
        gi.write_text("\n".join(lines + [".explodium/"]) + "\n")

    print(f"EXplodium installed in {project}")
    print(f"  1. Start the viewer:  cd {shlex.quote(str(project))} && {PY} {shlex.quote(str(HERE / 'explodium' / 'viewer.py'))}")
    print("  2. In VS Code: Cmd/Ctrl+Shift+P -> 'Simple Browser: Show' -> http://localhost:7777")
    print("  3. Run `claude` in the terminal, approve the explodium MCP server, and type a prompt.")


if __name__ == "__main__":
    main()
