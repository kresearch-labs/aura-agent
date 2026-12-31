"""AppServer: bounded hardened HTTP server on loopback only (plan 2.1/2.R.2).

- request line > 8 KB → 414; total headers > 32 KB or > 100 → 431
- body over the route's limit (1 MB; 25 MB for attachments) → 413 before any read
- 10 s read timeout per connection; the events route lifts it (it streams)
- 64-connection cap: a full gate keeps the accept loop fast, answered 503
- errors are JSON {error, code}, never a stack trace; Server header blank
"""

from __future__ import annotations

import http
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HTTPStatus = http.HTTPStatus

REQ_LINE_MAX = 8 * 1024
HEADERS_MAX = 32 * 1024
HEADERS_MAX_COUNT = 100
BODY_MAX = 1 * 1024 * 1024
# base64 inflates ~4/3: 25 MB decoded ≙ 34.5 MB on the wire; allow headroom
BODY_ATTACH_MAX = 35 * 1024 * 1024
READ_TIMEOUT = 10.0


class _HeaderOverflow(Exception):
    pass


class _CountedReader:
    """rfile wrapper for the header parse: caps total bytes AND line count."""

    def __init__(self, fp, max_bytes: int, max_lines: int):
        self.fp = fp
        self.max_bytes = max_bytes
        self.max_lines = max_lines
        self.used = 0
        self.lines = 0

    def readline(self, size: int = -1) -> bytes:
        line = self.fp.readline(size)
        self.used += len(line)
        self.lines += 1
        if self.used > self.max_bytes:
            raise _HeaderOverflow("headers too long")
        if self.lines > self.max_lines:
            raise _HeaderOverflow("too many headers")
        return line

    def read(self, size: int = -1) -> bytes:
        return self.fp.read(size)

    def __getattr__(self, name):
        return getattr(self.fp, name)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = ""          # The Server header exists but is blank
    sys_version = ""
    timeout = READ_TIMEOUT
    keep_alive = True

    def handle_one_request(self) -> None:
        """One request over the connection, with our limits enforced (the
        stdlib's loop is the reference; sizes and errors are ours)."""
        try:
            self.raw_requestline = self.rfile.readline(REQ_LINE_MAX + 1)
        except socket.timeout:
            self.close_connection = True
            return
        except (ConnectionResetError, BrokenPipeError):
            self.close_connection = True
            return
        if not self.raw_requestline:
            self.close_connection = True
            return
        if len(self.raw_requestline) > REQ_LINE_MAX:
            self.requestline = ""
            self.request_version = ""
            self.command = ""
            self._json_error(414, "request line too long", close=True)
            return
        real_rfile = self.rfile
        self.rfile = _CountedReader(real_rfile, HEADERS_MAX, HEADERS_MAX_COUNT)
        try:
            if not self.parse_request():
                return
        except _HeaderOverflow as e:
            self._json_error(431, str(e), close=True)
            return
        except socket.timeout:
            self.close_connection = True
            return
        except (ConnectionResetError, BrokenPipeError):
            self.close_connection = True
            return
        finally:
            self.rfile = real_rfile
        try:
            self.server.dispatch(self)
        except BrokenPipeError:
            self.close_connection = True
        except socket.timeout:
            self.close_connection = True

    # every method funnels to the same dispatcher: one gate, one order
    def do_GET(self):     self.server.dispatch(self)
    def do_POST(self):    self.server.dispatch(self)
    def do_PUT(self):     self.server.dispatch(self)
    def do_DELETE(self):  self.server.dispatch(self)
    def do_PATCH(self):   self.server.dispatch(self)
    def do_OPTIONS(self): self.server.dispatch(self)   # Never preflight here
    def do_HEAD(self):    self.server.dispatch(self)

    def log_message(self, *a) -> None:               # Quiet
        pass

    # ---------------------------------------------------- answers, errors --
    def version_string(self) -> str:
        return ""

    def send_response(self, code: int, message: str | None = None) -> None:
        super().send_response(code, message)
        from .headers import security_headers
        for k, v in security_headers().items():
            self.send_header(k, v)
        if str(getattr(self, "path", "")).startswith("/api/"):
            self.send_header("X-Aura-API", "1")

    def send_error(self, code: int, message=None, explain=None) -> None:
        """Never the stdlib HTML: JSON {error, code}, no stack traces."""
        text = HTTPStatus(code).phrase if message is None else str(message)
        self._json_error(code, text, close=True)
    def _json_error(self, code: int, text: str, close: bool = False,
                    extra: dict | None = None) -> None:
        payload = {"error": text, "code": code}
        if extra:
            payload.update(extra)
        body = json.dumps(payload).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if close:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            self.close_connection = True

    def answer(self, code: int, body: bytes, mime: str,
               cache: str | None = None, headers: dict | None = None) -> None:
        try:
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache or "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            self.close_connection = True

    def redirect(self, target: str, cookie: str | None = None) -> None:
        body = b""
        self.send_response(302)
        self.send_header("Location", target)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def clear_timeout(self) -> None:
        """The events route streams; a fixed read timeout would kill it."""
        self.__clear_done = True
        try:
            self.connection.settimeout(None)
        except OSError:
            pass


class AppServer(ThreadingHTTPServer):
    """ThreadingHTTPServer with a connection cap and a single dispatch."""
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, dispatcher, max_connections: int = 64):
        super().__init__(address, _Handler)
        self.app = dispatcher
        self.serving_until = None
        self._slots = threading.BoundedSemaphore(max_connections)

    @property
    def port(self) -> int:
        return self.server_address[1]

    def process_request(self, request, client_address) -> None:
        if not self._slots.acquire(timeout=0.2):
            # A full gate answers fast, but still uses the normal safe response
            # path, not a second raw HTTP writer.
            h = _Handler.__new__(_Handler)
            try:
                h.request = request
                h.client_address = client_address
                h.server = self
                h.setup()
                h.raw_requestline = b""
                h.requestline = ""
                h.request_version = "HTTP/1.1"
                h.command = ""
                h.path = "/api/v1/connection-limit"
                h.close_connection = True
                h._json_error(503, "connection limit", close=True)  # noqa: SLF001
            except OSError:
                pass
            finally:
                try:
                    h.finish()
                except OSError:
                    pass
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def dispatch(self, h: _Handler) -> None:
        try:
            self.app.handle(h)
        except BrokenPipeError:
            h.close_connection = True
        except Exception as e:            # noqa: BLE001 - never a stack trace
            import os
            from ..problem_report import note_error
            note_error(e, "desktop")
            if os.environ.get("AURA_APP_TB"):
                import traceback
                traceback.print_exc()
            h._json_error(500, f"internal error: {type(e).__name__}")


def b64_json_error(code: int, text: str) -> bytes:
    return json.dumps({"error": text, "code": code}).encode()


class GateRouter:
    """One gate, one order (E.5): Host → Origin → (/open: code) → signed in →
    method → content type → size → route. The only phase-2 routes are /open,
    the static shell, /api/v1/events (SSE) and /api/v1/quit."""

    stop_event: object | None = None

    def __init__(self, gate, static_root, runtimes=None, on_quit=None,
                 profile=None, workspace=None, work_profile=None):
        from ..runtime import capture
        from .. import paths
        capture.install()                 # Per-thread capture for api commands
        self.gate = gate
        self.static = static_root
        self.runtimes = runtimes
        self.on_quit = on_quit
        self.profile = profile
        self.workspace = workspace
        self.work_profile = work_profile or profile or paths.profile_name()

    # -------------------------------------------------------------- gate --
    def handle(self, h) -> None:
        gate = self.gate
        if not gate.host_ok(h.headers.get("Host")):
            h._json_error(403, "wrong Host", close=True)
            return
        if not gate.origin_ok(h.headers.get("Origin")):
            h._json_error(403, "wrong Origin", close=True)
            return
        path_only = h.path.split("?", 1)[0]

        if path_only == "/open":
            import urllib.parse
            code = urllib.parse.parse_qs(
                h.path.split("?", 1)[1] if "?" in h.path else "").get("code", [""])[0]
            if not gate.peek_code(code):
                h._json_error(401, "no or spent code")
                return
            if h.command != "GET":
                h._json_error(405, "method not allowed", close=True)
                return
            if not gate.take_code(code):
                h._json_error(401, "no or spent code")
                return
            h.redirect("/", cookie=gate.cookie())
            return

        if path_only.startswith("/api/"):
            cookie = gate.cookie_of(h.headers.get("Cookie"))
            attached = gate.attach_ok(h.headers.get("Authorization"))
            if path_only == "/api/v1/events":
                # EventSource uses cookies; a native CLI uses its bearer token.
                if not (attached or gate.signed_in(cookie, "1")):
                    h._json_error(401, "not signed in", close=True)
                    return
            elif not (attached or gate.signed_in(cookie, h.headers.get("X-Aura-App"))):
                h._json_error(401, "not signed in", close=True)
                return
            return self._api(h, path_only)

        if h.command not in ("GET", "HEAD"):
            h._json_error(405, "method not allowed", close=True)
            return
        self.static.serve(h, h.path)

    # -------------------------------------------------------------- api ---
    def _api(self, h, path_only: str) -> None:
        base = self.runtimes
        if path_only == "/api/v1/events":
            if h.command != "GET":
                h._json_error(405, "method not allowed")
                return
            if base is None:
                h._json_error(503, "no runtime")
                return
            from ..uiapi.events import handle_events
            after = h.headers.get("Last-Event-ID")
            if after is None:
                import urllib.parse
                after = urllib.parse.parse_qs(
                    h.path.split("?", 1)[1] if "?" in h.path else "").get(
                        "after", [None])[0]
            h.clear_timeout()
            if after is None:
                # Fresh page mounts read history through chat_read; replaying the
                # bus as well duplicates every live echo. Cursors still replay.
                latest = base.bus.recent(1)
                after = latest[-1].id if latest else 0
            handle_events(h, base.bus, int(after) if str(after or "").isdigit() else 0)
            return
        if path_only == "/api/v1/tty":
            from .tui import handle_tui
            handle_tui(h, self)
            return
        if path_only.startswith("/api/v1/"):
            if base is None:
                h._json_error(503, "no runtime")
                return
            from ..uiapi import routes as _routes
            from ..uiapi.errors import Refused
            try:
                answered = _routes.dispatch(h, self, h.command, h.path, h.path)
            except Refused as e:
                import json as _json
                h.answer(422, _json.dumps({"error": str(e) or "refused",
                                           "code": "refused"}).encode(),
                         "application/json; charset=utf-8")
                return
            if not answered:
                h._json_error(404, "unknown API route")
            return
        h._json_error(404, "unknown API route")

    def _body_check(self, h) -> bool:
        """Writes-only gate: POST + application/json; size cap
        before any read (413)."""
        if h.headers.get("Transfer-Encoding") is not None:
            h._json_error(400, "unsupported Transfer-Encoding", close=True)
            return False
        length = h.headers.get("Content-Length")
        n = 0
        if length is not None:
            text = str(length).strip()
            try:
                if not text or not text.isascii() or not text.isdigit():
                    raise ValueError("non-decimal Content-Length")
                n = int(text)
            except ValueError:
                h._json_error(400, "invalid Content-Length", close=True)
                return False
        attach = h.path.split("?", 1)[0].endswith("/attachments")
        limit = BODY_ATTACH_MAX if attach else BODY_MAX
        if n > 0:
            ctype = (h.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                h._json_error(415, "application/json only")
                return False
        if n > limit:
            h._json_error(413, f"body too long (over {limit} bytes)")
            return False
        return True

