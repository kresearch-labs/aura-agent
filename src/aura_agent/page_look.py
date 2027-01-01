"""page_look.py — open a page out of sight and see whether it works.

Aura makes web pages it can't see. This opens one in the Chrome or Edge that is
already on the computer (nothing to install: plain Python talks to it), with an
empty profile of its own, and reads what went wrong: script errors, missing
files, a page that stays empty or freezes.

The page gets less than the user's own browser gives it: no file outside its
project, no program on this computer that Aura didn't start, and the web only
through Aura's site list.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

START_LIMIT = 20.0        # Seconds the browser may take to start
PAGE_LIMIT = 10.0         # ... and the page to load and answer
SETTLE = 0.8              # A game draws its first frames in this time
MAX_ERRORS = 5
PAGE_ENDINGS = (".html", ".htm")
PART_ENDINGS = (".js", ".mjs", ".cjs", ".css", ".ts", ".tsx", ".jsx", ".svelte", ".vue", ".astro")
_LOCAL = ("localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0")


class Trouble(Exception):
    """The page could not be tested. That says nothing about the page."""


class Frozen(Exception):
    """The page stopped answering."""


def browser() -> tuple[str, str] | None:
    """(name, program) of a browser on this computer that can be driven."""
    found: list[tuple[str, str]] = []
    if os.name == "nt":
        roots = [os.environ.get(v, "") for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        for name, rel in (("Chrome", r"Google\Chrome\Application\chrome.exe"),
                          ("Edge", r"Microsoft\Edge\Application\msedge.exe"),
                          ("Brave", r"BraveSoftware\Brave-Browser\Application\brave.exe"),
                          ("Chromium", r"Chromium\Application\chrome.exe")):
            found += [(name, str(Path(r, rel))) for r in roots if r and Path(r, rel).is_file()]
    elif sys.platform == "darwin":
        for name, app in (("Chrome", "Google Chrome"), ("Edge", "Microsoft Edge"),
                          ("Brave", "Brave Browser"), ("Chromium", "Chromium")):
            for root in (Path("/Applications"), Path.home() / "Applications"):
                exe = root / f"{app}.app" / "Contents" / "MacOS" / app
                if exe.is_file():
                    found.append((name, str(exe)))
    else:
        for name, exes in (("Chrome", ("google-chrome", "google-chrome-stable")),
                           ("Edge", ("microsoft-edge", "microsoft-edge-stable")),
                           ("Brave", ("brave-browser",)),
                           ("Chromium", ("chromium", "chromium-browser"))):
            found += [(name, p) for p in map(shutil.which, exes) if p]
    return found[0] if found else None


# ------------------------------------------------------- talking to it --
class _Tab:
    """One page, over the browser's own debugging line (a small WebSocket)."""

    def __init__(self, url: str, on_event):
        u = urllib.parse.urlsplit(url)
        self.s = socket.create_connection((u.hostname, u.port), 5)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\n"
                        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                        "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            got = self.s.recv(1)
            if not got:
                raise Trouble("the browser closed the line")
            head += got
        self.n, self.on_event, self.buf = 0, on_event, b""
        self.stop = lambda: False

    def post(self, method: str, **params) -> int:
        self.n += 1
        data = json.dumps({"id": self.n, "method": method, "params": params}).encode()
        mask, n = os.urandom(4), len(data)
        head = b"\x81" + (bytes([128 | n]) if n < 126 else
                          b"\xfe" + struct.pack(">H", n) if n < 65536 else
                          b"\xff" + struct.pack(">Q", n))
        self.s.settimeout(5)
        self.s.sendall(head + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(data)))
        return self.n

    def _need(self, n: int, until: float) -> None:
        while len(self.buf) < n:
            if self.stop():
                raise Trouble("stopped")
            left = until - time.monotonic()
            if left <= 0:
                raise TimeoutError
            self.s.settimeout(min(left, 0.25))
            try:
                got = self.s.recv(1 << 16)
            except (socket.timeout, TimeoutError):
                continue
            if not got:
                raise Trouble("the browser closed")
            self.buf += got

    def _message(self, until: float) -> dict:
        """One whole message. Nothing is taken from the buffer before all of it
        is there, so running out of time in the middle loses nothing."""
        out, at = b"", 0
        while True:
            self._need(at + 2, until)
            first, n = self.buf[at], self.buf[at + 1] & 127
            size = {126: 2, 127: 8}.get(n, 0)
            self._need(at + 2 + size, until)
            if size:
                n = int.from_bytes(self.buf[at + 2:at + 2 + size], "big")
            start = at + 2 + size
            self._need(start + n, until)
            if first & 15 in (0, 1, 2):
                out += self.buf[start:start + n]
            at = start + n
            if first & 128 and first & 15 in (0, 1, 2):
                self.buf = self.buf[at:]
                return json.loads(out)

    def call(self, method: str, until: float, **params) -> dict:
        want = self.post(method, **params)
        while True:
            m = self._message(until)
            if m.get("id") == want:
                return m.get("result") or {}
            if "method" in m:
                self.on_event(m["method"], m.get("params") or {})

    def listen(self, seconds: float, until: float) -> None:
        end = min(until, time.monotonic() + seconds)
        while time.monotonic() < end:
            try:
                m = self._message(end)
            except TimeoutError:
                return
            if "method" in m:
                self.on_event(m["method"], m.get("params") or {})

    def close(self) -> None:
        try:
            self.s.close()
        except OSError:
            pass


_STATE = """(() => { const b = document.body; if (!b) return {text: "", things: 0, canvas: 0};
 const n = q => document.querySelectorAll(q).length;
 return {text: (b.innerText || "").trim().slice(0, 400), canvas: n("canvas"),
  things: n("canvas,img,svg,video,input,button,select,textarea,iframe,object,embed")}; })()"""

# Where one harmless click goes: a button that isn't part of a form, else the
# middle of the page. Never a link, never something that sends.
_SPOT = """(() => { const seen = e => { const r = e.getBoundingClientRect();
  return r.width > 4 && r.height > 4 && r.top >= 0 && r.left >= 0 && r.bottom <= innerHeight && r.right <= innerWidth
   && getComputedStyle(e).visibility !== "hidden" ? [r.left + r.width / 2, r.top + r.height / 2] : null; };
 const bad = e => !!(e && e.closest("a[href],form,input,select,textarea"));
 for (const e of document.querySelectorAll("button")) { const p = seen(e); if (p && !bad(e)) return p; }
 const p = [innerWidth / 2, innerHeight / 2]; return bad(document.elementFromPoint(...p)) ? null : p; })()"""


def _inside(url: str, root: Path) -> bool:
    """A file:// address inside the project, and nothing hidden in it."""
    try:
        u = urllib.parse.urlsplit(url)
        if u.netloc not in ("", "localhost"):
            return False
        p = Path(urllib.request.url2pathname(u.path)).resolve()
        rel = p.relative_to(root.resolve())
    except (ValueError, OSError):
        return False
    return not any(part.startswith(".") for part in rel.parts)


def _short(url: str) -> str:
    u = urllib.parse.urlsplit(url)
    return (urllib.parse.unquote(u.path.rsplit("/", 1)[-1]) if u.scheme == "file"
            else url.split("?", 1)[0])[:100]


def look(url: str, root: Path, *, click: bool = False, picture: bool = False, ports=(),
         proxy: int | None = None, env: dict | None = None, stop=lambda: False) -> dict:
    """Open `url` (a file:// page in `root`, or a server on one of `ports`).
    Returns {browser, errors, notes, text, canvas, clicked, jpeg}. Raises
    Trouble when it could not be tested."""
    have = browser()
    if have is None:
        raise Trouble("there is no Chrome or Edge on this computer")
    name, exe = have
    errors: dict[str, int] = {}
    notes: dict[str, int] = {}
    asked: dict[str, str] = {}
    shut: set[str] = set()

    def count(where: dict, text: str) -> None:
        text = re.sub(r"\s+", " ", text).strip()[:220]
        if text:
            where[text] = where.get(text, 0) + 1

    def allowed(u: str) -> bool:
        p = urllib.parse.urlsplit(u)
        if p.scheme == "file":
            return _inside(u, root)
        if p.scheme in ("http", "https") and (p.hostname or "") in _LOCAL:
            try:
                return (p.port or (443 if p.scheme == "https" else 80)) in ports
            except ValueError:
                return False
        return True

    def ours(u: str) -> bool:
        p = urllib.parse.urlsplit(u)
        return p.scheme == "file" or (p.hostname or "") in _LOCAL

    def on_event(method: str, p: dict) -> None:
        if method == "Fetch.requestPaused":
            u = p["request"]["url"]
            if allowed(u):
                tab.post("Fetch.continueRequest", requestId=p["requestId"])
            else:
                shut.add(u)
                count(notes, f"kept from the page: {_short(u)} (outside the project)")
                tab.post("Fetch.failRequest", requestId=p["requestId"], errorReason="AccessDenied")
        elif method == "Network.requestWillBeSent":
            asked[p["requestId"]] = p["request"]["url"]
        elif method == "Runtime.exceptionThrown":
            d = p["exceptionDetails"]
            say = (d.get("exception") or {}).get("description") or d.get("text") or "script error"
            at = _short(d["url"]) if d.get("url") else ""
            count(errors, f"{say.splitlines()[0]} ({at + ' ' if at else ''}line {d.get('lineNumber', 0) + 1})")
        elif method == "Runtime.consoleAPICalled" and p.get("type") == "error":
            count(notes, "the page's own error message: " + " ".join(
                str(a.get("value") or a.get("description") or "") for a in p.get("args") or [])[:200])
        elif method in ("Network.loadingFailed", "Network.responseReceived"):
            u = asked.get(p["requestId"], "")
            status = (p.get("response") or {}).get("status", 0)
            bad = (p.get("errorText", "") if method.endswith("Failed") else
                   f"answer {status}" if status >= 400 else "")
            if not bad or p.get("canceled") or u in shut or u.endswith("/favicon.ico") or not u:
                return
            if ours(u):
                count(errors, f"couldn't load {_short(u)} ({bad})")
            else:
                count(notes, f"couldn't get {_short(u)} from the internet")
        elif method == "Page.javascriptDialogOpening":
            tab.post("Page.handleJavaScriptDialog", accept=False)

    folder = tempfile.mkdtemp(prefix="aura-page-")
    argv = [exe, "--headless=new", "--remote-debugging-port=0", "--user-data-dir=" + folder,
            "--window-size=1100,700", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
            "--disable-sync", "--disable-background-networking", "--disable-component-update",
            "--mute-audio", "--hide-scrollbars"]
    if proxy:
        argv.append(f"--proxy-server=http://127.0.0.1:{proxy}")
    kw = ({"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt"
          else {"start_new_session": True})
    tab, p = None, None
    try:
        try:
            p = subprocess.Popen(argv + ["about:blank"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, env=env, **kw)
        except OSError as e:
            raise Trouble(f"{name} would not start ({e})") from None
        line, until = Path(folder, "DevToolsActivePort"), time.monotonic() + START_LIMIT
        port = ""
        while not port:
            if stop():
                raise Trouble("stopped")
            if p.poll() is not None or time.monotonic() > until:
                raise Trouble(f"{name} would not start hidden here")
            try:
                got = line.read_text(encoding="utf-8")
                port = got.split("\n")[0] if "\n" in got else ""
            except OSError:
                pass
            if not port:
                time.sleep(0.05)
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        where = ""
        while not where:
            if time.monotonic() > until:
                raise Trouble(f"{name} opened no page")
            with direct.open(f"http://127.0.0.1:{port}/json", timeout=5) as r:
                where = next((t["webSocketDebuggerUrl"] for t in json.load(r) if t.get("type") == "page"), "")
            if not where:
                time.sleep(0.05)
        tab = _Tab(where, on_event)
        tab.stop = stop
        until = time.monotonic() + START_LIMIT
        for part in ("Runtime", "Network", "Page"):
            tab.call(part + ".enable", until)
        tab.call("Browser.setDownloadBehavior", until, behavior="deny")
        tab.call("Fetch.enable", until, patterns=[{"urlPattern": "*"}])

        until = time.monotonic() + PAGE_LIMIT
        out = {"browser": name, "text": "", "canvas": 0, "clicked": False, "jpeg": b""}
        try:
            went = tab.call("Page.navigate", until, url=url)
            if went.get("errorText"):
                count(errors, f"the page did not open ({went['errorText']})")
            tab.listen(SETTLE, until)

            def ask(js: str):
                return (tab.call("Runtime.evaluate", until, expression=js, returnByValue=True)
                        .get("result") or {}).get("value")
            # Wait for a page that is still loading, within the page's time
            while ask("document.readyState") != "complete" and time.monotonic() < until - 3:
                tab.listen(0.3, until)
            if click and not errors:
                spot = ask(_SPOT)
                if spot:
                    for kind in ("mousePressed", "mouseReleased"):
                        tab.call("Input.dispatchMouseEvent", until, type=kind, x=spot[0], y=spot[1],
                                 button="left", clickCount=1)
                    out["clicked"] = True
                    tab.listen(SETTLE, until)
            state = ask(_STATE) or {}
            out.update(text=state.get("text", ""), canvas=state.get("canvas", 0))
            if not state.get("text") and not state.get("things"):
                count(notes, "the page shows no text, picture or button")
            if picture:
                out["jpeg"] = base64.b64decode(tab.call("Page.captureScreenshot", until, format="jpeg",
                                                        quality=55).get("data") or "")
        except TimeoutError:
            count(errors, "the page stopped answering (it froze, or something in it never ends)")
        out["errors"] = [t + (f" — {n} times" if n > 1 else "") for t, n in errors.items()]
        out["notes"] = [t for t in notes]
        return out
    except TimeoutError:
        raise Trouble(f"{name} did not answer") from None
    except (OSError, ValueError, KeyError) as e:
        raise Trouble(f"{name} could not be used ({type(e).__name__})") from None
    finally:
        if tab is not None:
            try:
                tab.post("Browser.close")
            except OSError:
                pass
            tab.close()
        if p is not None:
            try:
                p.wait(4)
            except subprocess.TimeoutExpired:
                from .tools.process import kill_tree
                kill_tree(p.pid)
        for _ in range(10):                # The browser lets go of its files a moment later
            shutil.rmtree(folder, ignore_errors=True)
            if not os.path.exists(folder):
                break
            time.sleep(0.2)
