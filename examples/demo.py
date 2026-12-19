"""Render two demo maps without Claude Code running.

    python3 examples/demo.py

thinking.svg  — the moment after you press Enter, before Claude has a plan
working.svg   — mid-way through, step 3 active, tool calls streaming in
"""
import os
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from explodium.explain import explain  # noqa: E402
from explodium.render import render_svg  # noqa: E402
from explodium.state import empty_state  # noqa: E402

os.environ.setdefault("CLAUDE_PROJECT_DIR", "/work/explodium")
OUT = ROOT / "examples"

PROMPT = "Add a /health endpoint to the FastAPI app and write a test for it"

# 1. Just pressed Enter
s = empty_state(PROMPT)
(OUT / "thinking.svg").write_text(render_svg(s))

# 2. Mid-way through the work
now = time.time()
s = empty_state(PROMPT)
s.update(
    title="Add a health check endpoint",
    phase="executing",
    thinking="The route works. Next I need a test that calls it through TestClient.",
    started=now - 95,
    updated=now,
    intent=[
        {"label": "A GET /health route that says the app is up", "detail": "Returns 200 and a tiny JSON body, e.g. {\"status\": \"ok\"}"},
        {"label": "A test that proves it works", "detail": "Pytest, using FastAPI's TestClient — no real server needed"},
        {"label": "Assumption: don't touch other routes", "detail": "Only main.py and a new test file change"},
    ],
    tools=[
        {"label": "Glob / Grep", "detail": "Find where the FastAPI app object is created"},
        {"label": "Read", "detail": "Open main.py to see how routes are written"},
        {"label": "Edit / Write", "detail": "Add the route, create tests/test_health.py"},
        {"label": "Bash", "detail": "Run pytest to check everything passes"},
    ],
    plan=[
        {"label": "Find the FastAPI app", "detail": "Search for `FastAPI(`", "status": "done"},
        {"label": "Add the /health route", "detail": "A small async function in main.py", "status": "done"},
        {"label": "Write the test", "detail": "tests/test_health.py with TestClient", "status": "active"},
        {"label": "Run the test suite", "detail": "pytest -q, fix anything that breaks", "status": "pending"},
        {"label": "Summarise the change", "detail": "Tell you what changed and how to call it", "status": "pending"},
    ],
    next=[
        {"label": "Check the database too", "detail": "Make /health ping Postgres so it fails when the DB is down"},
        {"label": "Wire it into Docker", "detail": "A HEALTHCHECK line so containers restart when unhealthy"},
        {"label": "Commit and open a PR", "detail": "git commit with a clear message"},
    ],
)
calls = [
    ("Glob", {"pattern": "**/*.py"}, "ok", 88),
    ("Grep", {"pattern": "FastAPI(", "path": "/work/explodium/app"}, "ok", 80),
    ("Read", {"file_path": "/work/explodium/app/main.py"}, "ok", 71),
    ("Edit", {"file_path": "/work/explodium/app/main.py"}, "ok", 52),
    ("Bash", {"command": "ls tests"}, "ok", 30),
    ("Write", {"file_path": "/work/explodium/tests/test_health.py"}, "running", 2),
]
s["events"] = [
    {"t": now - ago, "tool": t, "text": explain(t, i), "status": st} for t, i, st, ago in calls
]
(OUT / "working.svg").write_text(render_svg(s))
print("wrote", OUT / "thinking.svg", OUT / "working.svg")
