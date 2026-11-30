"""Tiny read-only web server for the report and the screener API.
Every request needs the access key: ?key=<VT_KEY> or header "X-VT-Key: <VT_KEY>".
CORS is open so your screener can call /api/rank/... from the browser or a server route."""
import os
import secrets
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

WWW = Path(os.environ.get("VT_WWW", Path(__file__).parent / "www"))
KEY = os.environ.get("VT_KEY", "")
PORT = int(os.environ.get("VT_PORT", "8787"))


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "X-VT-Key")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(204); self.end_headers()

    def _ok(self):
        q = parse_qs(urlparse(self.path).query)
        given = self.headers.get("X-VT-Key") or (q.get("key") or [""])[0]
        return bool(KEY) and secrets.compare_digest(given, KEY)

    def do_GET(self):
        if not self._ok():
            self.send_response(401); self.end_headers(); self.wfile.write(b"key required"); return
        self.path = urlparse(self.path).path
        super().do_GET()

    def list_directory(self, path):
        self.send_error(404); return None

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), partial(Handler, directory=str(WWW))).serve_forever()
