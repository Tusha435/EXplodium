"""EXplodium server: the live dashboard, its data API, and the telemetry inbox.

    python3 explodium/server.py              # http://localhost:7777
    python3 explodium/server.py --port 8080 --dir /path/to/project/.explodium

Open it in VS Code: Cmd/Ctrl+Shift+P -> "Simple Browser: Show" -> http://localhost:7777
"""
from __future__ import annotations

import argparse
import gzip
import http.server
import json
import os
import pathlib
import sys
import threading
import time
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import shutil
import subprocess
import tempfile

from explodium import db, doctor, otel, snapshot, transcript  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
_local = threading.local()


def con():
    if not hasattr(_local, "con"):
        _local.con = db.connect()
    return _local.con


def follow_transcripts(stop: threading.Event):
    """Keep reading new transcript lines for recently active sessions."""
    c = db.connect()
    while not stop.is_set():
        try:
            rows = c.execute("""SELECT s.id, s.transcript_path FROM sessions s
                                WHERE s.transcript_path IS NOT NULL AND (s.ended IS NULL OR s.ended > ?)""",
                             (time.time() - 120,)).fetchall()
            for r in rows:
                transcript.ingest(c, r["id"], r["transcript_path"])
        except Exception as e:
            print("transcript reader:", e, file=sys.stderr)
        stop.wait(0.8)


def catch_up():
    """On start, read every transcript we know about from where we left off."""
    c = db.connect()
    for r in c.execute("SELECT id, transcript_path FROM sessions WHERE transcript_path IS NOT NULL").fetchall():
        try:
            transcript.ingest(c, r["id"], r["transcript_path"])
        except Exception as e:
            print("catch-up:", e, file=sys.stderr)


REWRITE = """You are rewriting a prompt that a developer gave to Claude Code. Below is the original prompt and
a factual record of what happened when Claude Code ran it: where time was lost, what failed, and what it had
to discover. Write a shorter prompt that would have reached the same result faster.

Rules:
- Use only facts from the record or the original. Invent nothing: no files, commands or requirements that aren't there.
- Keep every real requirement and constraint. Drop hedging, repetition, and hypotheticals.
- State what Claude had to discover (file paths, the working command, missing packages) up front.
- Turn hedged wishes into plain decisions only when the record shows what was actually wanted; otherwise list them as open questions at the end.
- Reply with the new prompt only. No preamble.

ORIGINAL PROMPT ({chars} characters):
<<<
{prompt}
>>>

RECORD:
{record}
"""


def rewrite_with_claude(prompt_text, diag):
    exe = shutil.which("claude")
    if not exe:
        return {"error": "The claude command isn't on this machine's PATH, so EXplodium can't ask Claude Code to rewrite it. The draft above is built without it."}
    record = json.dumps({"stalls": [{k: s[k] for k in ("title", "detail", "fix")} for s in diag["stalls"]],
                         "facts": diag["facts"], "sentence_costs": [{"text": s["text"][:200], "cost_ms": s["cost_ms"], "hedges": s["hedges"],
                         "duplicate": s["duplicate"]} for s in diag["sentences"] if s["cost_ms"] or s["hedges"] or s["duplicate"]]},
                        indent=1)[:12000]
    msg = REWRITE.format(chars=len(prompt_text), prompt=prompt_text[:20000], record=record)
    env = dict(os.environ, EXPLODIUM_OFF="1")
    with tempfile.TemporaryDirectory() as tmp:  # outside the project, so this run isn't recorded as project work
        try:
            r = subprocess.run([exe, "-p", msg, "--output-format", "text"], cwd=tmp, env=env,
                               capture_output=True, text=True, timeout=240)
        except subprocess.TimeoutExpired:
            return {"error": "Claude Code took longer than 4 minutes. Try again."}
    if r.returncode != 0:
        return {"error": (r.stderr or r.stdout or "claude exited with an error").strip()[:600]}
    out = r.stdout.strip()
    return {"text": out, "chars": len(out)}


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "EXplodium/0.2"

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, default=str)
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        try:
            if u.path in ("/", "/index.html"):
                return self._send(200, (HERE / "dashboard.html").read_bytes(), "text/html; charset=utf-8")
            if u.path == "/api/snapshot":
                data = snapshot.build(con(), (q.get("session") or [None])[0])
                data["sessions"] = snapshot.sessions(con())
                return self._send(200, data)
            if u.path == "/api/doctor":
                sid = (q.get("session") or [None])[0]
                snap = snapshot.build(con(), sid)
                if snap.get("empty"):
                    return self._send(200, {"error": "nothing recorded yet"})
                idx = int((q.get("prompt") or [len(snap["prompts"]) - 1])[0])
                return self._send(200, doctor.diagnose(snap, idx, doctor.history(con(), snap["session"]["id"])))
            if u.path == "/api/raw":
                sid = (q.get("session") or [None])[0]
                rows = con().execute("SELECT id, t, source, name, payload FROM raw WHERE session_id=? "
                                     "ORDER BY id DESC LIMIT 300", (sid,)).fetchall()
                return self._send(200, [dict(r) for r in rows])
            if u.path == "/api/export":
                sid = (q.get("session") or [None])[0]
                data = snapshot.build(con(), sid)
                self.send_response(200)
                body = json.dumps(data, default=str, indent=2).encode()
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Disposition", f'attachment; filename="explodium-{sid or "latest"}.json"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                return self.wfile.write(body)
        except Exception as e:
            return self._send(500, {"error": repr(e)})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        if u.path == "/api/rewrite":
            try:
                req = json.loads(body or b"{}")
                snap = snapshot.build(con(), req.get("session"))
                diag = doctor.diagnose(snap, int(req.get("prompt", 0)), doctor.history(con(), snap["session"]["id"]))
                return self._send(200, rewrite_with_claude(snap["prompts"][diag["prompt"]]["text"], diag))
            except Exception as e:
                return self._send(200, {"error": repr(e)})
        if u.path in ("/v1/logs", "/v1/metrics", "/v1/traces"):
            if u.path == "/v1/logs":
                try:
                    otel.ingest_logs(con(), json.loads(body or b"{}"))
                except json.JSONDecodeError:
                    return self._send(415, {"error": "EXplodium accepts OTLP as http/json, not protobuf"})
                except Exception as e:
                    print("otel:", e, file=sys.stderr)
            return self._send(200, {"partialSuccess": {}})
        return self._send(404, {"error": "not found"})

    def log_message(self, *a):
        pass


def main():
    ap = argparse.ArgumentParser(description="EXplodium live dashboard")
    ap.add_argument("--port", type=int, default=int(os.environ.get("EXPLODIUM_PORT", 7777)))
    ap.add_argument("--dir", help="the .explodium folder (default: ./.explodium)")
    a = ap.parse_args()
    if a.dir:
        os.environ["EXPLODIUM_DIR"] = a.dir
    db.connect()
    catch_up()
    stop = threading.Event()
    threading.Thread(target=follow_transcripts, args=(stop,), daemon=True).start()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"EXplodium is live at http://localhost:{a.port}  (record: {db.data_dir() / 'explodium.db'})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        stop.set()


if __name__ == "__main__":
    main()
