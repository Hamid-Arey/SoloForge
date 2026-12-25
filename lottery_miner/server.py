"""Loopback-only HTTP API and static dashboard, with origin and CSRF checks."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets

from . import __version__

STATIC = Path(__file__).with_name("static")
ASSETS = {"/": ("index.html", "text/html; charset=utf-8"),
          "/index.html": ("index.html", "text/html; charset=utf-8"),
          "/styles.css": ("styles.css", "text/css; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/visualization.js": ("visualization.js", "text/javascript; charset=utf-8")}


def make_server(settings, engine, store) -> ThreadingHTTPServer:
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        server_version = "SoloForge/" + __version__

        def _allowed(self):
            port = self.server.server_address[1]
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            host = self.headers.get("Host", "")
            if host not in hosts:
                self._json(403, {"error": "Unrecognized local Host header"})
                return False
            origin = self.headers.get("Origin")
            if origin and origin != f"http://{host}":
                self._json(403, {"error": "Cross-origin request refused"})
                return False
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                self._json(403, {"error": "Cross-site request refused"})
                return False
            return True

        def _send(self, code, payload: bytes, content_type):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; "
                             "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
                             "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            if self.command != "HEAD":
                try:
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def _json(self, code, payload):
            self._send(code, json.dumps(payload, allow_nan=False).encode(), "application/json; charset=utf-8")

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            if not self._allowed():
                return
            path = self.path.split("?", 1)[0]
            if path == "/api/status":
                self._json(200, engine.snapshot())
            elif path == "/api/config":
                public = settings.public()
                public.update(version=__version__, chain=engine.chain)
                self._json(200, public)
            elif path == "/api/session":
                self._json(200, {"token": token})
            elif path == "/api/blocks":
                self._json(200, {"blocks": store.blocks()})
            elif path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
            elif path in ASSETS:
                name, content_type = ASSETS[path]
                self._send(200, (STATIC / name).read_bytes(), content_type)
            else:
                self._json(404, {"error": "Not found"})

        def do_POST(self):
            if not self._allowed():
                return
            supplied = self.headers.get("X-Miner-Token", "")
            if not secrets.compare_digest(supplied.encode("utf-8"), token.encode("ascii")):
                self._json(403, {"error": "Missing or invalid session token; reload the dashboard"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 1024:
                    raise ValueError("Expected a JSON object no larger than 1024 bytes")
                if self.headers.get_content_type() != "application/json":
                    raise ValueError("Expected application/json")
                if self.headers.get("Transfer-Encoding"):
                    raise ValueError("Transfer encoding is unsupported")
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict) or body:
                    raise ValueError("Expected an empty JSON object")
            except (ValueError, UnicodeError) as exc:
                self._json(400, {"error": str(exc)})
                return
            path = self.path.split("?", 1)[0]
            if path == "/api/start":
                started = engine.start()
                self._json(202 if started else 409, engine.snapshot() if started else {"error": "A session is already running"})
            elif path == "/api/stop":
                engine.stop()
                self._json(200, engine.snapshot())
            else:
                self._json(404, {"error": "Not found"})

        def log_message(self, format, *args):
            # Status polling is frequent; CLI state and the audit log are more useful.
            pass

        def setup(self):
            super().setup()
            self.connection.settimeout(10)

    server = ThreadingHTTPServer((settings.host, settings.port), Handler)
    server.daemon_threads = True
    return server
