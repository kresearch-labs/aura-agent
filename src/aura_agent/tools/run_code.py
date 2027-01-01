"""run_code.py — a script that calls Aura's tools.

The saving: the data between the calls stays in the script, only the printed
result comes back.

Aura: every call the script makes — `aura.call("read_file", path="a.py")` —
comes back over localhost (a token per run) into the SAME mediator: scope,
approvals, audit and receipts apply as if the model had made it. The script
itself is local code: it is graded and approved like run_command (in the same
sandbox on Linux when available).
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ..mediator import BlastRadius, Mediator, ToolSpec

NOT_FROM_SCRIPTS = {"run_code", "delegate", "helper_apply", "process_input", "clarify",
                    "settings_set", "memory_forget"}
MAX_CALLS = 200

_CLIENT = '''"""aura — call Aura's tools from this script (they pass Aura's checks)."""
import http.client, json, os, socket, urllib.request
_calls = []

def _open(req, timeout):
    path = os.environ.get("AURA_TOOLS_SOCKET", "")
    if not path:
        return urllib.request.urlopen(req, timeout=timeout)
    class Connection(http.client.HTTPConnection):
        def __init__(self, **kwargs):
            super().__init__("localhost", **kwargs)
            self.path = path
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(self.timeout)
            self.sock.connect(self.path)
    class Handler(urllib.request.HTTPHandler):
        def http_open(self, request):
            return self.do_open(lambda host, **kwargs: Connection(**kwargs), request)
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), Handler()).open(req, timeout=timeout)

def call(tool, **args):
    _calls.append(tool)
    req = urllib.request.Request(os.environ["AURA_TOOLS_URL"],
        data=json.dumps({"tool": tool, "args": args}).encode(),
        headers={"Content-Type": "application/json", "X-Aura-Token": os.environ["AURA_TOOLS_TOKEN"]})
    with _open(req, timeout=600) as r:
        out = json.loads(r.read())
    if out.get("error"):
        raise RuntimeError(out["error"])
    return out["result"]
'''


class _UnixHTTPServer(ThreadingHTTPServer):
    """HTTP over a workspace Unix socket: no TCP/network-namespace escape.
    Windows Python has no AF_UNIX; this class is then never used (the
    loopback bridge below serves instead), but it must still import."""
    address_family = getattr(socket, "AF_UNIX", socket.AF_INET)

    def server_bind(self):
        self.socket.bind(self.server_address)
        self.server_name, self.server_port = "localhost", 0


class ToolSession:
    """One authenticated localhost bridge into the caller's own mediator."""

    def __init__(self, mediator: Mediator, dispatch: dict, on_call=None,
                 socket_dir: Path | None = None):
        self.token = secrets.token_hex(16)
        self.calls: list[str] = []
        self.on_call = on_call
        self.socket_dir = Path(socket_dir) if socket_dir is not None else None
        session = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                def reply(obj):
                    body = json.dumps(obj, default=str).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                if self.headers.get("X-Aura-Token") != session.token:
                    self.send_response(403)
                    self.end_headers()
                    return
                try:
                    req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                    tool, a = str(req.get("tool", "")), req.get("args") or {}
                except ValueError:
                    return reply({"error": "bad request"})
                if len(session.calls) >= MAX_CALLS:
                    return reply({"error": f"more than {MAX_CALLS} tool calls in one script"})
                if tool in NOT_FROM_SCRIPTS or tool not in dispatch or tool not in mediator.tools:
                    session.record(tool, "refused")
                    return reply({"error": f"'{tool}' can't be called from a script"})
                session.calls.append(tool)
                try:
                    # the same mediator: scope, approvals, audit
                    res = mediator.execute(tool, a, dispatch[tool])
                except Exception as e:                       # noqa: BLE001
                    session.notify(tool, "error")
                    return reply({"error": f"{type(e).__name__}: {e}"})
                session.notify(tool, "ok")
                reply({"result": res})

        if self.socket_dir is not None and not hasattr(socket, "AF_UNIX"):
            self.socket_dir = None          # No Unix sockets here: use loopback
        if self.socket_dir is not None:
            self.socket_dir.mkdir(parents=True, exist_ok=True)
            previous = Path.cwd()
            try:
                # Bind a one-character relative name so long workspace paths
                # never exceed AF_UNIX's small platform address limit.
                os.chdir(self.socket_dir)
                self.srv = _UnixHTTPServer("s", H)  # Ty: ignore[invalid-argument-type]
            finally:
                os.chdir(previous)
            self.url = "http://localhost/"
        else:
            self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
            self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True,
                                       name="aura-run-code-rpc")
        self.thread.start()

    def record(self, tool: str, status: str) -> None:
        self.calls.append(f"{tool} (refused)")
        self.notify(tool, status)

    def notify(self, tool: str, status: str) -> None:
        if self.on_call is None:
            return
        try:
            self.on_call({"tool": tool, "status": status})
        except Exception:                                # noqa: BLE001
            pass

    def close(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(2)
        if self.socket_dir is not None:
            try:
                (self.socket_dir / "s").unlink()
                self.socket_dir.rmdir()
            except OSError:
                pass


def run_code(mediator: Mediator, dispatch: dict, root: Path, args: dict) -> str:
    code = str(args.get("code", ""))
    if not code.strip():
        return "error: give the Python code to run"
    timeout = max(5, min(int(args.get("timeout", 120) or 120), 600))
    session = ToolSession(mediator, dispatch)
    tmp = Path(tempfile.mkdtemp(prefix="aura-code-"))
    try:
        (tmp / "aura.py").write_text(_CLIENT, encoding="utf-8")
        (tmp / "script.py").write_text(code, encoding="utf-8")
        # The script runs like a command. Network stays on so it can reach
        # Aura's own tool server on localhost; scripts that reach out
        # themselves ask first (autonomy.run_code_is_g3).
        extra = {"PYTHONPATH": str(tmp) + os.pathsep + os.environ.get("PYTHONPATH", ""),
                 "AURA_TOOLS_URL": session.url,
                 "AURA_TOOLS_TOKEN": session.token, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        try:
            from ..sandbox import run_sandboxed
            from ..sandbox_os import only_boxed
            with only_boxed(getattr(mediator, "need_box", False)):
                p, _sb_note = run_sandboxed(f'"{sys.executable}" "{tmp / "script.py"}"', Path(root),
                                            cwd=str(root), timeout=timeout, network=True,
                                            extra_env=extra)
            out, err, code_ = p.stdout, p.stderr, p.returncode
        except subprocess.TimeoutExpired as e:
            out, err, code_ = (e.stdout or ""), f"stopped after {timeout} s", -1
            out = out.decode("utf-8", "replace") if isinstance(out, bytes) else out
    finally:
        session.close()
        try:
            for f in tmp.iterdir():
                f.unlink()
            tmp.rmdir()
        except OSError:
            pass
    try:
        from ..secrets_guard import scrub_secrets
        out, err = scrub_secrets(out or ""), scrub_secrets(err or "")
    except Exception:                                    # noqa: BLE001
        pass
    used = ", ".join(session.calls[:30]) + (f" … ({len(session.calls)} calls)" if len(session.calls) > 30 else "")
    return json.dumps({"exit_code": code_, "stdout": out, "stderr": err[-4000:],
                       "tool_calls": used or "none"}, ensure_ascii=False)


def register(mediator: Mediator, root: Path, dispatch: dict) -> None:
    mediator.register(ToolSpec("run_code", BlastRadius.EXECUTE, lambda a: None))
    dispatch["run_code"] = lambda a: run_code(
        mediator, dispatch, Path(getattr(mediator, "work_dir", None) or root), a)
