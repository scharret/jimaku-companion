"""HTTP server: JSON API for the page, static files and health endpoints. Stdlib only."""

import json
import logging
import re
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from companion.jellyfin import JellyfinError
from companion.tracker import ConflictError, Tracker

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
# A fixed whitelist instead of mapping URL paths to files: no path traversal by construction.
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
}
ITEM_ID = re.compile(r"^[0-9a-fA-F-]{32,36}$")
MAX_BODY = 1024


class Handler(BaseHTTPRequestHandler):
    tracker: Tracker  # bound by make_server()
    server_version = "jimaku-companion"

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path in STATIC_FILES:
            self._static(*STATIC_FILES[url.path])
            return
        routes = {
            "/api/state": self._state,
            "/api/cues": self._cues,
            "/healthz": self._healthz,
            "/readyz": self._readyz,
        }
        route = routes.get(url.path)
        if route is None:
            self._json(404, {"error": "not found"})
            return
        route(parse_qs(url.query))

    def do_POST(self) -> None:
        if urlsplit(self.path).path != "/api/command":
            self._json(404, {"error": "not found"})
            return
        # Only JSON: a cross-site page cannot send it without a CORS preflight, which we never
        # answer, so a random website cannot pause your TV through this API.
        if self.headers.get_content_type() != "application/json":
            self._json(415, {"error": "expected application/json"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length < 0:
                # rfile.read(-1) reads until the client closes: it would pin this thread forever.
                raise ValueError("negative Content-Length")
            if length > MAX_BODY:
                self._json(413, {"error": "body too large"})
                return
            body = json.loads(self.rfile.read(length) or b"{}")
            command, position = body["command"], body.get("position_ms")
            if not isinstance(command, str) or not (position is None or _is_int(position)):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            self._json(400, {"error": 'expected {"command": str, "position_ms": int?}'})
            return

        def run_command() -> dict:
            self.tracker.command(command, position)
            return {"ok": True}

        self._guarded(run_command)

    # --- routes ---------------------------------------------------------------------

    def _state(self, _query: dict) -> None:
        self._json(200, self.tracker.state())

    def _cues(self, query: dict) -> None:
        item = query.get("item", [""])[0]
        index = query.get("index", [""])[0]
        if not ITEM_ID.match(item) or not index.isdigit():
            self._json(400, {"error": "expected ?item=<id>&index=<int>"})
            return
        self._guarded(
            lambda: {
                "item": item,
                "index": int(index),
                "cues": [asdict(c) for c in self.tracker.cues(item, int(index))],
            }
        )

    def _healthz(self, _query: dict) -> None:
        # Liveness: the process serves HTTP. Jellyfin being down must not restart us.
        self._json(200, {"ok": True})

    def _readyz(self, _query: dict) -> None:
        ready = self.tracker.ready()
        self._json(200 if ready else 503, {"ready": ready})

    # --- helpers --------------------------------------------------------------------

    def _guarded(self, action: Any) -> None:
        try:
            payload = action()
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
        except ConflictError as exc:
            self._json(409, {"error": str(exc)})
        except JellyfinError as exc:
            self._json(502, {"error": str(exc)})
        else:
            self._json(200, payload)

    def _json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        self._send(status, body, "application/json; charset=utf-8", "no-store")

    def _static(self, name: str, content_type: str) -> None:
        self._send(200, (STATIC_DIR / name).read_bytes(), content_type, "no-cache")

    def _send(self, status: int, body: bytes, content_type: str, cache: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args: Any) -> None:
        # The page polls every second: access logs only at DEBUG.
        log.debug("%s %s", self.address_string(), fmt % args)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def make_server(tracker: Tracker, host: str, port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"tracker": tracker})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server
