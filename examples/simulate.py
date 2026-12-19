"""Replay a realistic Claude Code session through EXplodium, no Claude Code needed.

    python3 explodium/server.py --dir /tmp/explodium-demo/.explodium     # terminal 1
    python3 examples/simulate.py --dir /tmp/explodium-demo/.explodium    # terminal 2

It drives the real hook script, writes a transcript in Claude Code's format,
and posts telemetry to the server, exactly as Claude Code would.
The story: a /login endpoint returns 500 on a wrong password; Claude finds
the bug, hits a failing test, an API overload and a permission prompt, and
fixes it.

--live       play it in real time (about a minute) so you can watch it build
--until N    stop after step N to leave the session mid-flight
"""
import argparse
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.request
import uuid as uuidlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
HOOK = [sys.executable, str(ROOT / "explodium" / "hooks.py")]
SID = "demo-" + uuidlib.uuid4().hex[:8]
MODEL = "claude-opus-5-5"
PROJECT = "/home/you/shopfront"

PROMPT = "The /login endpoint returns 500 when someone types a wrong password. Find out why, fix it, and run the tests."

LONG_PROMPT = """Hey, so I have this FastAPI shop backend and I think there's maybe something wrong with the login. Basically when someone types a wrong password the /login endpoint returns 500 instead of a proper error, which is really bad for the frontend team because they show a generic crash screen.
I want you to find out why the login endpoint is crashing on a wrong password. I'm not sure where the login code lives, it might be in the auth folder or somewhere in app, I guess you can search for it.
Please fix it so it returns the correct status code. I think it should be 401 or maybe 403, whatever is more correct, you decide.
Also it would be nice if you could perhaps check how FastAPI recommends returning errors, ideally following their docs.
Make sure you don't change any other routes. Don't touch the signup flow.
Please fix it so it returns the correct status code.
And run the tests at the end to make sure everything passes. I think we use pytest but I'm not 100% sure, and some tests might be async so you might need some plugin or something like that.
Imagine a user types the wrong password three times, hypothetically we might want rate limiting later, but not now.
Just make sure everything passes and tell me what you changed and why, etc."""

AUTH_PY = '''from fastapi import APIRouter, HTTPException
from .security import verify_password
from .db import get_user

router = APIRouter()

@router.post("/login")
async def login(body: LoginBody):
    user = await get_user(body.email)
    verify_password(body.password, user.password_hash)  # raises ValueError on mismatch
    return {"token": issue_token(user)}
'''

# (seconds after the prompt, kind, payload)
# kinds: model = an API response (thinking/text/tool calls), tool = a tool run
STEPS = [
    ("model", dict(rid="req_01", dur=3.1, ttft=1.4, ctx=18400, out=210, think=(
        "A 500 means an exception escaped the route unhandled. A wrong password should be a 401. "
        "First I need to find where /login is defined."), text="I'll start by finding the login route.",
        calls=[("t1", "Grep", {"pattern": "def login", "path": PROJECT + "/app"})])),
    ("tool", dict(id="t1", dur=0.4, resp={"matches": ["app/auth.py:9: async def login(body: LoginBody):"]})),
    ("model", dict(rid="req_02", dur=2.2, ttft=0.9, ctx=18900, out=95, think=(
        "It's in app/auth.py. Reading the whole route will show what happens on a bad password."),
        calls=[("t2", "Read", {"file_path": PROJECT + "/app/auth.py"})])),
    ("tool", dict(id="t2", dur=0.1, resp={"file": {"content": AUTH_PY}})),
    ("model", dict(rid="req_03", dur=4.6, ttft=2.1, ctx=19650, out=320, think=(
        "Found it: verify_password raises ValueError on a mismatch and nothing catches it, so FastAPI turns it "
        "into a 500. The fix is to catch it and raise HTTPException(401). Before editing, I want to see what the "
        "existing tests expect, and how FastAPI recommends returning auth errors."),
        text="The bug: `verify_password` raises on a mismatch and the route doesn't catch it. Checking the tests and FastAPI's guidance before I change anything.",
        calls=[("t3", "Read", {"file_path": PROJECT + "/tests/test_auth.py"}),
               ("t4", "WebFetch", {"url": "https://fastapi.tiangolo.com/tutorial/handling-errors/", "prompt": "How to return 401"})])),
    ("tool", dict(id="t3", dur=0.1, resp={"file": {"content": "def test_login_bad_password(client):\n    r = client.post('/login', json={...})\n    assert r.status_code == 401\n"}})),
    ("tool", dict(id="t4", dur=2.8, resp={"result": "Use raise HTTPException(status_code=401, detail=...)"})),
    ("model", dict(rid="req_04", dur=3.9, ttft=1.6, ctx=24100, out=260, think=(
        "The test expects 401, and the docs confirm HTTPException is the right tool. Editing the route now."),
        calls=[("t5", "Edit", {"file_path": PROJECT + "/app/auth.py", "old_string": "verify_password(body.password, user.password_hash)",
                               "new_string": "try:\n        verify_password(...)\n    except ValueError:\n        raise HTTPException(403, 'Wrong email or password')"})])),
    ("tool", dict(id="t5", dur=0.2, wait=6.5, resp={"success": True})),
    ("model", dict(rid="req_05", dur=2.0, ttft=0.8, ctx=24700, out=80, think="Edit applied. Running the test suite to confirm.",
        calls=[("t6", "Bash", {"command": "pytest -q tests/test_auth.py", "description": "Run auth tests"})])),
    ("tool", dict(id="t6", dur=3.4, fail="FAILED tests/test_auth.py::test_login_bad_password - assert 403 == 401\n1 failed, 6 passed in 2.91s")),
    ("api_error", dict(rid="req_06a", dur=1.2, status=529, error="overloaded_error: Overloaded")),
    ("model", dict(rid="req_06", dur=3.3, ttft=1.5, ctx=25600, out=190, think=(
        "My mistake: I used 403 (forbidden) but a wrong password means not authenticated, which is 401. "
        "The test caught it. Fixing the status code."),
        text="The test caught a mistake: I used 403, but a wrong password is a 401. Fixing that.",
        calls=[("t7", "Edit", {"file_path": PROJECT + "/app/auth.py", "old_string": "HTTPException(403", "new_string": "HTTPException(401"})])),
    ("tool", dict(id="t7", dur=0.2, resp={"success": True})),
    ("model", dict(rid="req_07", dur=2.4, ttft=1.0, ctx=26300, out=120, think=(
        "Rerunning. The async tests also need pytest-asyncio, which isn't installed, so I'll install it in the same command."),
        calls=[("t8", "Bash", {"command": "pip install -q pytest-asyncio && pytest -q", "description": "Install test plugin and run all tests"})])),
    ("tool", dict(id="t8", dur=9.1, resp={"stdout": "........\n8 passed in 3.40s", "stderr": "", "interrupted": False})),
    ("model", dict(rid="req_08", dur=5.2, ttft=1.2, ctx=27000, out=410, think="All 8 tests pass. Summarising the cause and the fix for the user.",
        text="Fixed. `verify_password` raised `ValueError` on a wrong password and nothing caught it, so FastAPI returned 500. "
             "The route now catches it and returns 401. All 8 tests pass.", calls=[])),
]


class Replay:
    def __init__(self, live, base, transcript, port):
        self.live, self.base, self.t, self.port = live, base, 0.0, port
        self.transcript = transcript

    def at(self):
        return self.base + self.t

    def advance(self, secs):
        if self.live:
            time.sleep(secs)
        self.t += secs

    def hook(self, event, **fields):
        d = {"session_id": SID, "transcript_path": str(self.transcript), "cwd": PROJECT,
             "hook_event_name": event, "permission_mode": "default", **fields}
        env = dict(os.environ)
        if not self.live:
            env["EXPLODIUM_NOW"] = str(self.at())
        subprocess.run(HOOK, input=json.dumps(d), text=True, env=env, check=False)

    def write(self, entry):
        entry.setdefault("timestamp", time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(self.at())) + f".{int((self.at() % 1) * 1000):03d}Z")
        entry.setdefault("sessionId", SID)
        with open(self.transcript, "a") as f:
            f.write(json.dumps(entry) + "\n")

    def otel(self, name, attrs):
        recs = [{"timeUnixNano": str(int(self.at() * 1e9)), "body": {"stringValue": f"claude_code.{name}"},
                 "attributes": [{"key": k, "value": ({"intValue": str(v)} if isinstance(v, int) and not isinstance(v, bool)
                                                     else {"doubleValue": v} if isinstance(v, float)
                                                     else {"boolValue": v} if isinstance(v, bool)
                                                     else {"stringValue": str(v)})}
                                for k, v in {"event.name": name, "session.id": SID, **attrs}.items()]}]
        body = json.dumps({"resourceLogs": [{"resource": {"attributes": []}, "scopeLogs": [{"logRecords": recs}]}]}).encode()
        try:
            urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.port}/v1/logs", body,
                                                          {"Content-Type": "application/json"}), timeout=3)
        except Exception as e:
            print("  (telemetry not sent, is the server running?)", e)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="/tmp/explodium-demo/.explodium")
    ap.add_argument("--port", type=int, default=7777)
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--long", action="store_true", help="use a long, rambling version of the prompt")
    ap.add_argument("--until", type=int, default=0, help="stop after this many tool calls")
    a = ap.parse_args()
    os.environ["EXPLODIUM_DIR"] = a.dir
    pathlib.Path(a.dir).mkdir(parents=True, exist_ok=True)
    transcript = pathlib.Path(a.dir) / f"{SID}.jsonl"
    total = sum(s[1].get("dur", 0) + s[1].get("wait", 0) for s in STEPS) + 4
    r = Replay(a.live, time.time() if a.live else time.time() - total, transcript, a.port)

    r.hook("SessionStart", source="startup", model=MODEL)
    r.advance(1.5)
    prompt = LONG_PROMPT if a.long else PROMPT
    r.hook("UserPromptSubmit", prompt=prompt)
    r.write({"type": "user", "uuid": uuidlib.uuid4().hex, "message": {"role": "user", "content": prompt}})
    r.otel("user_prompt", {"prompt_length": len(prompt)})
    pending, tools_done = {}, 0
    for kind, s in STEPS:
        if kind == "api_error":
            r.advance(s["dur"])
            r.otel("api_error", {"request_id": SID + s["rid"], "model": MODEL, "status_code": s["status"],
                                 "error": s["error"], "duration_ms": s["dur"] * 1000, "attempt": 1})
            r.advance(0.6)
        elif kind == "model":
            r.advance(s["dur"])
            usage = {"input_tokens": 12 + s["out"] // 9, "output_tokens": s["out"],
                     "cache_read_input_tokens": int(s["ctx"] * 0.92), "cache_creation_input_tokens": s["ctx"] - int(s["ctx"] * 0.92) - 12 - s["out"] // 9}
            blocks = [{"type": "thinking", "thinking": s["think"], "signature": "sig"}]
            if s.get("text"):
                blocks.append({"type": "text", "text": s["text"]})
            for tid, name, inp in s["calls"]:
                blocks.append({"type": "tool_use", "id": SID + tid, "name": name, "input": inp})
            for b in blocks:
                r.write({"type": "assistant", "uuid": uuidlib.uuid4().hex, "requestId": SID + s["rid"],
                         "message": {"id": "msg_" + SID + s["rid"], "model": MODEL, "role": "assistant", "content": [b], "usage": usage}})
            r.otel("api_request", {"request_id": SID + s["rid"], "model": MODEL, "duration_ms": s["dur"] * 1000, "ttft_ms": s["ttft"] * 1000,
                                   "input_tokens": usage["input_tokens"], "output_tokens": s["out"],
                                   "cache_read_tokens": usage["cache_read_input_tokens"],
                                   "cache_creation_tokens": usage["cache_creation_input_tokens"],
                                   "cost_usd": round(s["ctx"] * 0.5e-6 + s["out"] * 25e-6, 5), "request_status": "success"})
            for tid, name, inp in s["calls"]:
                pending[tid] = (name, inp)
                r.hook("PreToolUse", tool_name=name, tool_input=inp, tool_use_id=SID + tid)
                r.advance(0.05)
        else:
            name, inp = pending.pop(s["id"])
            tid = SID + s["id"]
            if s.get("wait"):
                r.hook("PermissionRequest", tool_name=name, tool_input=inp, tool_use_id=tid)
                r.hook("Notification", message=f"Claude needs your permission to use {name}", notification_type="permission_prompt")
                r.advance(s["wait"])
            r.advance(s["dur"])
            if s.get("fail"):
                r.hook("PostToolUseFailure", tool_name=name, tool_input=inp, tool_use_id=tid, error=s["fail"])
            else:
                r.hook("PostToolUse", tool_name=name, tool_input=inp, tool_use_id=tid, tool_response=s["resp"])
            r.write({"type": "user", "uuid": uuidlib.uuid4().hex, "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": tid, "content": json.dumps(s.get("resp") or s.get("fail"))}]}})
            r.otel("tool_result", {"tool_name": name, "tool_use_id": tid, "success": not s.get("fail"),
                                   "duration_ms": s["dur"] * 1000, "decision_type": "accept",
                                   "decision_source": "user_temporary" if s.get("wait") else "config"})
            tools_done += 1
            if a.until and tools_done >= a.until:
                print(f"stopped after {tools_done} tool calls (session {SID} left running)")
                return
    r.advance(0.3)
    r.hook("Stop", stop_hook_active=False)
    print(f"replayed session {SID}")


if __name__ == "__main__":
    main()
