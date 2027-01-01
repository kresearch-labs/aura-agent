"""lsp.py — talk to language servers the user already has.

Aura does the same with whatever server is installed (pyright / basedpyright,
typescript-language-server, gopls, rust-analyzer, clangd) — a small stdio
JSON-RPC client (LSP 3.17/3.18 base framing: Content-Length + JSON), one server
per language, started on first use, kept for the session. Pull diagnostics are
used when offered (also when registered dynamically after `initialized`, as
pyright does); otherwise the pushed ones are awaited. No server → nothing
changes (the built-in symbol map and search stay).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

SERVERS = {   # Language id: (file extensions, candidate commands)
    "python": ((".py", ".pyi"), (["basedpyright-langserver", "--stdio"],
                                 ["pyright-langserver", "--stdio"], ["pylsp"])),
    "typescript": ((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"),
                   (["typescript-language-server", "--stdio"],)),
    "go": ((".go",), (["gopls"],)),
    "rust": ((".rs",), (["rust-analyzer"],)),
    "c": ((".c", ".h", ".cc", ".cpp", ".hpp"), (["clangd"],)),
}
WAIT_S = 3.0


def language_of(path: str) -> str | None:
    ext = os.path.splitext(str(path))[1].lower()
    for lang, (exts, _) in SERVERS.items():
        if ext in exts:
            return lang
    return None


def own_dir():
    """Where Aura keeps the checkers it installs itself: no administrator
    rights, nothing of the user's changed."""
    from .paths import aura_home
    return aura_home() / "checkers"


def find_server(lang: str) -> list[str] | None:
    """The first installed command for this language (env AURA_LSP_<LANG>
    overrides, e.g. AURA_LSP_PYTHON="my-server --stdio"; "off" uses none)."""
    env = os.environ.get(f"AURA_LSP_{lang.upper()}", "").strip()
    if env.lower() in ("off", "none", "0"):
        return None
    if env:
        import shlex                    # Quoted paths with spaces work on Windows too
        return [t.strip('"\'') for t in shlex.split(env, posix=False)]
    for cmd in SERVERS.get(lang, ((), ()))[1]:
        exe = shutil.which(cmd[0]) or shutil.which(
            cmd[0], path=str(own_dir() / "node_modules" / ".bin"))
        if exe:
            return [exe] + cmd[1:]
    if lang == "python":                # Basedpyright added to Aura's own Python
        import sysconfig
        for d in {sysconfig.get_path("scripts"), os.path.dirname(sys.executable)}:
            for n in ("basedpyright-langserver", "basedpyright-langserver.exe"):
                p = os.path.join(d or "", n)
                if d and os.path.isfile(p):
                    return [p, "--stdio"]
    if lang == "c":                     # LLVM's installer and Homebrew's llvm don't add it to PATH
        for p in (os.path.expandvars(r"%ProgramFiles%\LLVM\bin\clangd.exe"),
                  "/opt/homebrew/opt/llvm/bin/clangd", "/usr/local/opt/llvm/bin/clangd"):
            if os.path.isfile(p):
                return [p]
    return None


def installed() -> dict:
    return {lang: (find_server(lang) or [None])[0] for lang in SERVERS}


def _uri(p: Path) -> str:
    return Path(p).resolve().as_uri()


class Client:
    """One language server over stdio."""

    def __init__(self, cmd: list[str], root: Path):
        self.root = Path(root).resolve()
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, cwd=str(self.root))
        self._id = 0
        self._lock = threading.Lock()
        self._replies: dict = {}
        self.diags: dict = {}                   # Uri -> list of diagnostics
        self._diag_event = threading.Event()
        self._registered = threading.Event()        # A dynamic registration arrived
        self.pull = False
        self.versions: dict = {}
        threading.Thread(target=self._reader, daemon=True).start()
        init = self.request("initialize", {
            "processId": os.getpid(), "rootUri": _uri(self.root),
            "workspaceFolders": [{"uri": _uri(self.root), "name": self.root.name}],
            "capabilities": {"textDocument": {
                "publishDiagnostics": {}, "diagnostic": {"dynamicRegistration": True},
                "definition": {}, "references": {}, "documentSymbol": {}},
                "workspace": {"symbol": {}}}}, timeout=30)
        caps = (init or {}).get("capabilities") or {}
        self.pull = bool(caps.get("diagnosticProvider"))
        self.notify("initialized", {})
        # Servers like pyright say "pull" in a registration sent AFTER
        # 'initialized' — a fast machine asked before it arrived and then
        # waited for pushes that never come
        if not self.pull:
            self._registered.wait(1.0)

    # ------------------------------------------------------------ wire --
    def _send(self, msg: dict) -> None:
        body = json.dumps(msg).encode("utf-8")
        with self._lock:
            self.proc.stdin.write(f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
            self.proc.stdin.flush()

    def _reader(self) -> None:
        f = self.proc.stdout
        while True:
            length = None
            while True:
                line = f.readline()
                if not line:
                    return
                line = line.strip()
                if not line:
                    break
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":", 1)[1])
            if length is None:
                continue
            try:
                msg = json.loads(f.read(length))
            except ValueError:
                continue
            self._handle(msg)

    def _handle(self, msg: dict) -> None:
        if "id" in msg and "method" not in msg:                 # A reply
            self._replies[msg["id"]] = msg
            return
        method = msg.get("method")
        if method == "textDocument/publishDiagnostics":
            p = msg.get("params") or {}
            self.diags[p.get("uri")] = p.get("diagnostics") or []
            self._diag_event.set()
        elif method == "client/registerCapability":
            for reg in (msg.get("params") or {}).get("registrations") or []:
                if reg.get("method") == "textDocument/diagnostic":
                    self.pull = True                             # Pyright does this
            self._registered.set()
            self._send({"jsonrpc": "2.0", "id": msg["id"], "result": None})
        elif "id" in msg:                                        # Other requests: empty OK
            self._send({"jsonrpc": "2.0", "id": msg["id"], "result": None})

    def request(self, method: str, params: dict, timeout: float = 10):
        self._id += 1
        rid = self._id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        end = time.time() + timeout
        while time.time() < end:
            if rid in self._replies:
                return self._replies.pop(rid).get("result")
            if self.proc.poll() is not None:
                return None
            time.sleep(0.02)
        return None

    def notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    # ------------------------------------------------------- features --
    def sync(self, path: Path, text: str) -> str:
        uri = _uri(path)
        v = self.versions.get(uri, 0) + 1
        self.versions[uri] = v
        if v == 1:
            self.notify("textDocument/didOpen", {"textDocument": {
                "uri": uri, "languageId": language_of(str(path)) or "plaintext",
                "version": v, "text": text}})
        else:
            self.notify("textDocument/didChange", {"textDocument": {"uri": uri, "version": v},
                                                   "contentChanges": [{"text": text}]})
        return uri

    def diagnostics(self, path: Path, text: str, wait: float = WAIT_S) -> list[dict]:
        uri = self.sync(path, text)
        if self.pull:
            r = self.request("textDocument/diagnostic", {"textDocument": {"uri": uri}}, timeout=wait)
            if isinstance(r, dict) and isinstance(r.get("items"), list):
                return r["items"]
        self._diag_event.clear()
        self.diags.pop(uri, None)
        end = time.time() + wait
        while time.time() < end and uri not in self.diags:
            self._diag_event.wait(0.1)
            if self.pull:                                # The registration came late: ask
                r = self.request("textDocument/diagnostic", {"textDocument": {"uri": uri}},
                                 timeout=max(1.0, end - time.time()))
                if isinstance(r, dict) and isinstance(r.get("items"), list):
                    return r["items"]
                break
        return self.diags.get(uri, [])

    def close(self) -> None:
        try:
            self.request("shutdown", {}, timeout=2)
            self.notify("exit", {})
        except Exception:                                # noqa: BLE001
            pass
        try:
            self.proc.kill()
        except Exception:                                # noqa: BLE001
            pass


_CLIENTS: dict = {}


def client_for(path: str, root: Path) -> Client | None:
    lang = language_of(path)
    if not lang:
        return None
    key = (lang, str(Path(root).resolve()))
    c = _CLIENTS.get(key)
    if c is not None and c.proc.poll() is None:
        return c
    cmd = find_server(lang)
    if not cmd:
        return None
    try:
        c = _CLIENTS[key] = Client(cmd, root)
    except (OSError, ValueError):
        return None
    if len(_CLIENTS) == 1:
        import atexit
        atexit.register(shutdown_all)          # Servers end with Aura
    return c


def errors_after_edit(path: str, root: Path, limit: int = 8) -> str:
    """'' or a short report of the server's errors for this file."""
    try:
        p = Path(root) / path
        c = client_for(path, root)
        if c is None or not p.is_file():
            return ""
        items = c.diagnostics(p, p.read_text(encoding="utf-8", errors="replace"))
    except Exception:                                    # noqa: BLE001
        return ""
    errs = [d for d in items if d.get("severity", 1) == 1]
    # which errors this change brought: compared with the last check of this
    # file (by message — line numbers move when lines are added). The first
    # check of a file has nothing to compare with, so it says "in the file".
    from collections import Counter
    key = str(Path(root, path).resolve())
    msgs = Counter(_msg(d) for d in errs)
    old = _LAST.get(key)
    _LAST[key] = msgs
    if not errs:
        return (f"language server: no errors left in {path} (this change fixed "
                f"{sum(old.values())})") if old else ""
    if old is None:
        lines = [f"line {d['range']['start']['line'] + 1}: {_msg(d)}" for d in errs[:limit]]
        more = f" (+{len(errs) - limit} more)" if len(errs) > limit else ""
        return (f"language server: {len(errs)} error(s) in {path}{more} (some may be "
                "older than this change) — " + "; ".join(lines))
    fresh_left = msgs - old
    new = []
    for d in errs:
        if fresh_left[_msg(d)] > 0:
            fresh_left[_msg(d)] -= 1
            new.append(d)
    older = len(errs) - len(new)
    if not new:
        return f"language server: no new errors from this change ({older} older ones still in {path})"
    lines = [f"line {d['range']['start']['line'] + 1}: {_msg(d)}" for d in new[:limit]]
    more = f" (+{len(new) - limit} more)" if len(new) > limit else ""
    return (f"language server: {len(new)} NEW error(s) from this change in {path}{more} — "
            + "; ".join(lines) + (f" ({older} older ones still there)" if older else ""))


_LAST: dict[str, object] = {}            # File → its errors at the last check


def _msg(d: dict) -> str:
    return str(d.get("message", "")).splitlines()[0][:160] if d.get("message") else ""


def shutdown_all() -> None:
    for c in list(_CLIENTS.values()):
        c.close()
    _CLIENTS.clear()
