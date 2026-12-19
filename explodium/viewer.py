"""Live viewer. Serves the current map and refreshes it as Claude works.

    python3 explodium/viewer.py            # http://localhost:7777
    python3 explodium/viewer.py --port 8080 --dir /path/to/project/.explodium

In VS Code: Ctrl/Cmd+Shift+P -> "Simple Browser: Show" -> http://localhost:7777
and drag that tab next to your terminal.
"""
from __future__ import annotations

import argparse
import http.server
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from explodium import state as st  # noqa: E402

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>EXplodium</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  html,body{margin:0;background:#0d1017;color:#8a91a3;font:13px system-ui,sans-serif}
  #map svg{width:100%;height:auto;display:block}
  #bar{position:fixed;right:12px;bottom:10px;display:flex;gap:8px;align-items:center}
  #bar a,#bar button{color:#8a91a3;background:#161a24;border:1px solid #2a3144;border-radius:8px;
    padding:5px 10px;font:inherit;cursor:pointer;text-decoration:none}
  #dot{width:8px;height:8px;border-radius:50%;background:#8fd16a}
</style></head><body>
<div id="map">Waiting for your first prompt in Claude Code…</div>
<div id="bar"><span id="dot"></span><span id="status">live</span>
  <a href="/latest.svg" download="explodium-map.svg">Save SVG</a>
  <a href="/history">History</a></div>
<script>
let last = "";
async function tick(){
  try{
    const r = await fetch("/latest.svg?t="+Date.now(), {cache:"no-store"});
    if(r.ok){ const svg = await r.text();
      if(svg !== last){ document.getElementById("map").innerHTML = svg; last = svg; }
      document.getElementById("dot").style.background="#8fd16a";
      document.getElementById("status").textContent="live";
    }
  }catch(e){ document.getElementById("dot").style.background="#f7768e";
    document.getElementById("status").textContent="viewer offline"; }
}
tick(); setInterval(tick, 700);
</script></body></html>"""


def make_handler(root: pathlib.Path):
    class H(http.server.BaseHTTPRequestHandler):
        def _send(self, code, body: bytes, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path in ("/", "/index.html"):
                return self._send(200, PAGE.encode(), "text/html; charset=utf-8")
            if path == "/latest.svg":
                f = root / "latest.svg"
                if f.exists():
                    return self._send(200, f.read_bytes(), "image/svg+xml")
                return self._send(404, b"", "text/plain")
            if path == "/history":
                files = sorted((root / "history").glob("*.svg"), reverse=True)
                links = "".join(f'<li><a style="color:#7aa2f7" href="/history/{f.name}">{f.stem}</a></li>' for f in files)
                html = f'<body style="background:#0d1017;color:#e7e9ef;font:14px system-ui;padding:24px"><h3>Past prompts</h3><ul>{links or "<li>none yet</li>"}</ul><a style="color:#8a91a3" href="/">back to live</a></body>'
                return self._send(200, html.encode(), "text/html; charset=utf-8")
            if path.startswith("/history/") and path.endswith(".svg"):
                f = root / "history" / pathlib.Path(path).name
                if f.exists():
                    return self._send(200, f.read_bytes(), "image/svg+xml")
            return self._send(404, b"not found", "text/plain")

        def log_message(self, *a):
            pass

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("EXPLODIUM_PORT", 7777)))
    ap.add_argument("--dir", help="the .explodium folder (default: ./.explodium)")
    a = ap.parse_args()
    if a.dir:
        os.environ["EXPLODIUM_DIR"] = a.dir
    root = st.base_dir()
    if not (root / "latest.svg").exists():
        st.render_to_disk(st.empty_state("Waiting for your first prompt…"), root)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(root))
    print(f"EXplodium live at http://localhost:{a.port}  (watching {root})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
