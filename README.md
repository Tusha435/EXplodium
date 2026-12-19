# EXplodium

**An exploded view of Claude Code.** One live dashboard that shows every step Claude Code takes, *why* it took it, and what it cost: model time, tool time, time waiting on you, every API request on the network, the context window growing turn by turn, and every failure and retry.

Then it tells you why your prompt stalled, and hands you a leaner one.

![EXplodium dashboard](docs/dashboard-top.png)

<details><summary>Full dashboard, light and dark</summary>

![Full dashboard](docs/dashboard.png)
![Dark mode](docs/dashboard-dark.png)

</details>

```
your prompt ─► API request ─► reasoning + tool calls ─► permission ─► tool runs ─► result joins the context ─┐
                   ▲                                                                                           │
                   └───────────────────────────── repeats until no more tool calls ───────────────────────────┘
```

Claude Code is that loop. EXplodium records each pass through it, and takes each step apart.

## What you see

| Part | What it shows |
|---|---|
| **Live status + loop** | Whether Claude is thinking, running a tool, or waiting for you, and which stage of the loop it's in right now |
| **Clocks** | Wall time split into thinking (model), running tools, and waiting on you. Median time to first token, tokens written, context peak, cost, and local overhead (time the API calls don't explain) |
| **Exploded timeline** | One clock, five lanes: You, Model, Tools, Network, Problems. Each API request shows time-to-first-token vs. writing. Each tool call gets a numbered callout. Permission waits are hatched. Failures are in red |
| **Parts list** | Every tool used, how many times, total time, failures. Files read and changed. Every machine it talked to and why (pypi.org because of `pip install`, your git remote because of `git push`…) |
| **Steps** | Each tool call in plain English, with the reasoning Claude wrote just before it |
| **Step anatomy** | One step, taken apart in five stages: **why** Claude chose it → the **API request** that produced it (loop turn, context size, latency, cost) → the **permission** check → what **ran** on your machine (command, diff, files, hosts) → what went **back into the context** (output size, how much bigger the next request was) |
| **Raw events** | Every hook and telemetry event exactly as Claude Code sent it. For debugging Claude Code itself |
| **Prompt doctor** | Your prompt, marked up: hedges underlined, repeated lines struck out, and the time cost beside each line. Where it stalled (searching for files, failures and recoveries, permission waits, slow turns), with a fix for each. A leaner prompt built only from facts this project's sessions established. Optionally, **Rewrite with Claude Code** runs `claude -p` on your machine to polish it |
| **Network** | Every request to Anthropic's API: latency bar split at first token, tokens sent, % read from cache, tokens written, retries and status codes |
| **Context window** | How much Claude re-reads each turn: cached, new and written, so you can see the context grow |
| **Problems and pauses** | Failures, API errors and retries, permission prompts, compactions and helper agents, in order, each linked to its step |

Everything is recorded to `.explodium/explodium.db` (SQLite) in your project, so every session stays replayable. Export any session as JSON from the footer.

## Where the data comes from

EXplodium only uses what Claude Code officially exposes. No patching, no proxying your traffic.

1. **Hooks** (every event: session start/end, prompts, before/after each tool, permission requests, failures, notifications, helper agents, compaction). They give exact timing and every tool's input and output. About 30 ms per event.
2. **The session transcript** Claude Code already writes (`~/.claude/projects/…/*.jsonl`). It gives Claude's reasoning, which API request produced which tool call, and token usage.
3. **Claude Code's OpenTelemetry export**, pointed at the local dashboard. It gives true network latency per request, time to first token, retries and HTTP status codes, cost, and tool execution time separate from the time spent waiting for you.

## Install

Needs Python 3.9+ and nothing else.

```bash
git clone https://github.com/Tusha435/explodium
python3 explodium/install.py /path/to/your/project
```

Then:

1. Start the dashboard from your project: `python3 /path/to/explodium/explodium/server.py`
2. In VS Code: `Cmd/Ctrl+Shift+P` → **Simple Browser: Show** → `http://localhost:7777`, and drag it beside your terminal
3. Run `claude` in the VS Code terminal and give it a task

Options: `--compat` registers only long-standing hook events (for older Claude Code versions). `--port` changes the port. `--uninstall` removes EXplodium's hooks and settings but keeps your record.

**Heads-up:** the installer sets Claude Code's telemetry variables in the project's `.claude/settings.json`. If you already export telemetry somewhere else, those settings will point it at EXplodium for this project instead.

## Try it without Claude Code

```bash
python3 explodium/server.py --dir /tmp/explodium-demo/.explodium
python3 examples/simulate.py --dir /tmp/explodium-demo/.explodium --long   # in a second terminal
```

The simulator replays a realistic debugging session through the real hooks, transcript format and telemetry: a `/login` route returning 500, a wrong status code caught by a failing test, an API overload and retry, a permission prompt, and a missing test plugin. Add `--live` to watch it build in real time, or `--until 4` to leave it mid-flight.

## Honest limits

- **Reasoning text** shows only when Claude Code stores it in the transcript. When it stores thinking without readable text, EXplodium says so instead of inventing it.
- **Line-level costs** in the prompt doctor link sentences to steps by shared words. Read them as pointers, not verdicts.
- **The leaner prompt** is assembled from your own sentences and recorded facts. It invents nothing, but it's only as good as what the session discovered.
- Hook event names follow Claude Code's current hooks reference. On older versions use `--compat`.

## Settings

| Env var | Effect |
|---|---|
| `EXPLODIUM_OFF=1` | Hooks record nothing |
| `EXPLODIUM_PORT` | Dashboard port (default 7777) |
| `EXPLODIUM_DIR` | Where the record lives (default `<project>/.explodium`) |
