# EXplodium

**See what Claude Code is thinking, doing, and doing next — as a live SVG mind map inside VS Code.**

The moment you press Enter in Claude Code, EXplodium draws a mind map:

- **Centre:** your prompt
- **Left:** how Claude understood it, and which tools it will reach for
- **Right:** its step-by-step plan (steps light up as it works) and what you'll probably want next
- **Bottom:** every tool call so far, explained in plain English ("Searching your code for 'def login' to find where it lives")
- **Legend:** what Claude Code's own terminal symbols mean (the shimmering word, ● tool lines, ⎿ results, plan mode)

![working](examples/working.svg)

## How it works

| Piece | What it does |
|---|---|
| `UserPromptSubmit` hook | Resets the map and tells Claude to draw its plan before touching anything |
| `explodium` MCP server | Gives Claude `visualize_thinking` (draw the map) and `update_step` (mark steps active/done) |
| `PreToolUse` / `PostToolUse` hooks | Log every tool call, translate it to plain English, mark it done or failed |
| `Stop` hook | Marks the session finished and saves a snapshot to `.explodium/history/` |
| `viewer.py` | Serves the map at `http://localhost:7777` and refreshes it live |

Pure Python 3.9+, no dependencies.

## Install

```bash
git clone https://github.com/Tusha435/explodium
python3 explodium/install.py /path/to/your/project
```

Then:

1. Start the viewer from your project: `python3 /path/to/explodium/explodium/viewer.py`
2. In VS Code: `Ctrl/Cmd+Shift+P` → **Simple Browser: Show** → `http://localhost:7777`. Drag the tab beside your terminal.
3. Run `claude` in the VS Code terminal, approve the `explodium` MCP server when asked, and type a prompt.

## Try it without Claude Code

```bash
python3 examples/demo.py   # writes examples/thinking.svg and examples/working.svg
```

## Settings

| Env var | Effect |
|---|---|
| `EXPLODIUM_OFF=1` | Hooks do nothing |
| `EXPLODIUM_QUIET=1` | Keep logging tool calls, but don't ask Claude to draw a plan |
| `EXPLODIUM_PORT` | Viewer port (default 7777) |
| `EXPLODIUM_DIR` | Where state and SVGs go (default `<project>/.explodium`) |

## Honest limits

- "Predicted next" is Claude's own forecast, written before it acts. It's a good guess, not a guarantee.
- The plan is what Claude says it will do; the timeline is what it actually did. Comparing the two is the point.
- Claude's raw hidden reasoning isn't exposed by hooks. The "Now:" line is the summary Claude chooses to share.
