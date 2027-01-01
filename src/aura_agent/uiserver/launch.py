"""aura app entry: profile lock, port pick, browser open (plan 2.5).

One Aura app server per project of a profile: `core_dir()/app.lock` holds {port, pid,
started}; a live, answering lock is reused, a dead one is replaced. Binds
loopback only (127.0.0.1, plus an ::1 mirror when the OS has one). The
browser opens in app mode (`--app=`) when a Chromium-family browser is
found; else the default browser on the sign-in URL.
"""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path

from .. import paths

LOCK_NAME = "app.lock"


@dataclass
class AppLaunch:
    url: str                          # The sign-in URL (with the one-time code)
    port: int
    reused: bool
    servers: list = None              # AppServer(s) we started (None when reused)
    runtimes: object | None = None
    gate: object | None = None
    stop_event: object | None = None


def core_dir(profile_name: str | None = None, eng: Path | None = None) -> Path:
    """Where one project's running app is recorded: inside the profile, one
    folder per project, so two projects of a profile can be open at once."""
    root = paths.profile_dir(profile_name or paths.profile_name())
    if eng is None:
        return root
    import hashlib
    from ..paths import one_name
    key = hashlib.sha256(one_name(eng).encode("utf-8")).hexdigest()[:12]
    return root / "app" / key


def lock_path(profile_name: str | None = None, eng: Path | None = None) -> Path:
    return core_dir(profile_name, eng) / LOCK_NAME


def read_lock(profile_name: str | None = None, eng: Path | None = None) -> dict | None:
    try:
        return json.loads(lock_path(profile_name, eng).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        # Windows: NEVER os.kill(pid, 0) — that delivers CTRL_C to the whole
        # console. OpenProcess is the safe probe.
        # Opening the process is not enough: a process that already exited can
        # still be opened while a handle to it lingers. Check it is still
        # running (STILL_ACTIVE), as running.alive does.
        from ..running import alive
        return alive(int(pid))
    import os
    try:
        os.kill(pid, 0)                 # Probe only
    except ProcessLookupError:
        return False
    except PermissionError:
        return True                     # Not ours but definitely alive
    except OSError:
        return False
    return True


def _answers(port: int, timeout: float = 1.5) -> bool:
    """A live Aura app answers / on loopback with a 2xx/4xx (its own gate)."""
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/", timeout=timeout) as r:
            return 200 <= r.status < 500
    except Exception:
        return False


def probe_lock(profile_name: str | None = None, eng: Path | None = None) -> dict | None:
    """The lock if its server is alive and answering, else None."""
    lock = read_lock(profile_name, eng)
    if not lock:
        return None
    port, pid = lock.get("port"), lock.get("pid")
    if not port or not pid:
        return None
    if not _pid_alive(int(pid)) or not _answers(int(port)):
        return None
    return lock


def _write_lock(profile_name: str | None, port: int, pid: int,
                started: float | None = None, eng: Path | None = None) -> None:
    p = lock_path(profile_name, eng)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    record = {"port": port, "pid": pid,
              "started": round(time.time(), 1) if started is None else started}
    tmp.write_text(json.dumps(record), encoding="utf-8")
    tmp.replace(p)


def remove_lock(profile_name: str | None = None, port: int | None = None,
                eng: Path | None = None) -> None:
    """Drop the lock — only when it names OUR port (a newer generation may
    own its own by now; never steal it)."""
    lock = read_lock(profile_name, eng)
    if port is not None and lock and lock.get("port") != port:
        return
    try:
        lock_path(profile_name, eng).unlink(missing_ok=True)
    except OSError:
        pass


# ------------------------------------------------------------- servers -----

def _model_setup_label(profile_name: str | None, model_profile: str | None) -> str:
    if model_profile or profile_name:
        return str(model_profile or profile_name)
    from .. import profile_store
    return profile_store.active_name()


def launch_stack(profile_name: str | None, runtimes, dist: Path | None = None,
                 model_profile: str | None = None):
    """Bind the app server (and maybe an ::1 mirror), return
    (servers, gate, router). Nothing cached: every call is a fresh gate."""
    from .auth import Gate
    from .http import AppServer, GateRouter
    from .static import StaticRoot

    if dist is None:
        # web/dist lands here by the vite build; src/aura_agent/webui/dist
        dist = Path(__file__).resolve().parents[1] / "webui" / "dist"
    dist = Path(dist)
    if not dist.is_dir():
        # source checkout without a build: plain words + a build
        # card when a node toolchain can actually run the build
        import shutil
        msg = (f"the app build is missing ({dist}) — run `pnpm build` in web/")
        if shutil.which("pnpm") or shutil.which("npx"):
            raise FileNotFoundError(
                msg + "\n+---------------------------------------------------+\n"
                      "| build card: the web UI compiles in one step       |\n"
                      "|   1. cd web          (the app's source)           |\n"
                      "|   2. pnpm install    (once, or after a deps bump) |\n"
                      "|   3. pnpm build      → writes src/aura_agent/     |\n"
                      "|      webui/dist — then re-run `aura app`          |\n"
                      "+---------------------------------------------------+")
        raise FileNotFoundError(msg)
    static = StaticRoot(dist)

    holder: dict = {}
    stop_event = threading.Event()

    def quit_now():
        # stop the turns, the programs Aura started, then the server, and
        # drop the lock (like the terminal's Ctrl+C twice)
        for rt in list(getattr(runtimes, "by_id", {}).values()):
            try:
                rt.stop()
            except Exception:            # noqa: BLE001
                pass
            try:
                reg = getattr(rt.m, "_procs", None)
                if reg is not None:
                    reg.shutdown()
            except Exception:            # noqa: BLE001
                pass
        try:
            if runtimes is not None:
                runtimes.shutdown()
        except Exception:                # noqa: BLE001
            pass
        try:
            from .attach import revoke_credential
            revoke_credential(profile_name,
                              getattr(router, "_attach_lock", None))
        except Exception:                # noqa: BLE001 - shutdown must continue
            pass
        remove_lock(profile_name, port=holder.get("port"),
                    eng=getattr(runtimes, "eng", None))
        for s in holder.get("servers", []):
            try:
                s.shutdown()
                s.server_close()
            except OSError:
                pass
        # Wake the ordinary launcher only after its HTTP servers have closed.
        stop_event.set()

    servers = []
    serving = []
    try:
        srv = AppServer(("127.0.0.1", 0), None)  # Placeholder until router exists
        servers.append(srv)
        gate = Gate(srv.port)
        workspace = paths.workspace_for(Path(runtimes.eng)) if runtimes is not None else None
        router = GateRouter(gate, static, runtimes=runtimes, on_quit=quit_now,
                            profile=_model_setup_label(profile_name, model_profile), workspace=workspace,
                            work_profile=paths.profile_name())
        router.stop_event = stop_event
        import os
        router.close_when_unused = os.environ.pop("AURA_APP_SWITCHED", "") == "1"
        threading.Thread(target=_close_when_unused, args=(router, runtimes, quit_now),
                         daemon=True, name="aura-app-unused").start()
        if runtimes is not None:
            from ..uiapi.scheduled import tell_job_news
            threading.Thread(target=tell_job_news, args=(runtimes, stop_event), daemon=True,
                             name="aura-app-jobs").start()
        srv.app = router
        threading.Thread(target=srv.serve_forever, daemon=True,
                         name="aura-app-server").start()
        serving.append(srv)

        if _has_v6():
            class _V6Server(AppServer):
                address_family = socket.AF_INET6
            mirror = _V6Server(("::1", srv.port), router)
            servers.append(mirror)
            threading.Thread(target=mirror.serve_forever, daemon=True,
                             name="aura-app-server6").start()
            serving.append(mirror)

        holder["port"] = srv.port
        holder["servers"] = servers
        return servers, gate, router
    except BaseException:
        for server in servers:
            try:
                if server in serving:
                    server.shutdown()
                server.server_close()
            except OSError:
                pass
        stop_event.set()
        raise


UNUSED_MINUTES = 10


def _in_use(runtimes) -> bool:
    """A window or terminal is attached, or something is still working."""
    if getattr(getattr(runtimes, "bus", None), "_subs", None):
        return True
    from ..background import list_handles
    from ..cronops import running_here
    from ..tools import process
    return (running_here() or any(rt.running or rt.requests.open(chat)
                for chat, rt in list(getattr(runtimes, "by_id", {}).items()))
            or any(p.running() for reg in list(process._ALL)
                   for p in list(getattr(reg, "procs", {}).values()))
            or any(x.get("status") == "running" for x in list_handles()))


def _close_when_unused(router, runtimes, quit_now) -> None:
    """An app the window moved away from (or that a switch started) ends by
    itself once nothing has used it for a while; others stay until Quit."""
    quiet = 0
    while not router.stop_event.wait(60):
        try:
            busy = not router.close_when_unused or _in_use(runtimes)
        except Exception:                        # noqa: BLE001 - unsure means in use
            busy = True
        quiet = 0 if busy else quiet + 1
        if quiet >= UNUSED_MINUTES:
            quit_now()
            return


def _has_v6() -> bool:
    try:
        s = socket.socket(socket.AF_INET6)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("::1", 0))
        s.close()
        return True
    except OSError:
        return False


# ------------------------------------------------------------- browsers ----

_WIN_APP_PATHS = [
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths",
    r"Software\Microsoft\Windows\CurrentVersion\App Paths",
]
_LINUX_NAMES = ["google-chrome", "google-chrome-stable", "chromium",
                "chromium-browser", "microsoft-edge", "brave-browser"]


def _win_registry(exe_name: str) -> str | None:
    """Windows registry App Paths — HKCU fallback covers per-user installs."""
    if sys.platform != "win32":
        return None
    import winreg
    for hive, root in ((winreg.HKEY_LOCAL_MACHINE, _WIN_APP_PATHS[0]),
                       (winreg.HKEY_CURRENT_USER, _WIN_APP_PATHS[1])):
        try:
            with winreg.OpenKey(hive, root + "\\" + exe_name) as k:
                val, _ = winreg.QueryValueEx(k, "")
                if val and Path(val).exists():
                    return val
        except OSError:
            continue
    return None


def _is_wsl() -> bool:
    try:
        return "microsoft" in Path("/proc/version").read_text(
            encoding="utf-8", errors="replace").lower()
    except OSError:
        return False


def _wsl_windows(exe_name: str) -> str | None:
    """WSL→Windows interop: fixed install locations via /mnt/c."""
    if not _is_wsl():
        return None
    dirs = {"chrome.exe": "Google/Chrome/Application",
            "msedge.exe": "Microsoft/Edge/Application"}
    sub = dirs.get(exe_name)
    if not sub:
        return None
    for base in ("/mnt/c/Program Files", "/mnt/c/Program Files (x86)",
                 "/mnt/c/Program Files (Arm64)"):
        p = Path(base) / sub / exe_name
        if p.exists():
            return str(p)
    return None


def find_browser() -> list[str] | None:
    """argv for a Chromium-family browser in app mode, else None (the caller
    falls back to webbrowser). Order per 2.R.5: Windows registry → WSL fixed
    paths → Linux PATH names → macOS balloon."""
    if sys.platform == "win32":
        for exe in ("chrome.exe", "msedge.exe"):
            p = _win_registry(exe)
            if p:
                return [p]
    wsl_found = _wsl_windows("chrome.exe") or _wsl_windows("msedge.exe")
    if wsl_found:
        return [wsl_found]
    for name in _LINUX_NAMES:
        p = shutil.which(name)
        if p:
            return [p]
    if sys.platform == "darwin":
        chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        if chrome.exists():
            return [str(chrome)]
    return None


def open_browser(url: str) -> bool:
    """App mode when a Chromium-family browser is found; the default browser
    else. True when something fired, False when nothing did (the caller
    prints the URL for hand-typing)."""
    argv = find_browser()
    if argv is not None:
        try:
            subprocess.Popen(argv + [f"--app={url}"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except OSError:
            pass
    try:
        return bool(webbrowser.open(url))
    except Exception:                     # noqa: BLE001
        return False


# ---------------------------------------------------------------- open -----

def open_app(profile_name: str | None = None, no_browser: bool = False,
             test: bool = False, runtimes=None, dist: Path | None = None,
             model_profile: str | None = None, eng: Path | None = None) -> AppLaunch:
    if test:
        return _open_app_regular(profile_name=profile_name, no_browser=no_browser,
                                 test=True, runtimes=runtimes, dist=dist,
                                 model_profile=model_profile)
    if eng is None:
        eng = getattr(runtimes, "eng", None)
    if eng is None:
        from ..cli import engagement_dir
        eng = engagement_dir(None)
    import os
    import time
    from ..runtime.shared_service import _WouldStartElsewhere, startup_reservation
    inherited = os.environ.get("AURA_CORE_STARTUP_RESERVATION")
    deadline = time.monotonic() + 30.0
    while True:
        try:
            with startup_reservation(profile_name, inherit=inherited, eng=eng):
                return _open_app_regular(profile_name=profile_name,
                                         no_browser=no_browser, test=False,
                                         runtimes=runtimes, dist=dist,
                                         model_profile=model_profile, eng=eng)
        except _WouldStartElsewhere:
            # Another process may be constructing the shared core. Check its
            # healthy endpoint before spending another 50ms waiting.
            if probe_lock(profile_name, eng) is not None:
                return _open_app_regular(profile_name=profile_name,
                                         no_browser=no_browser, test=False,
                                         runtimes=runtimes, dist=dist,
                                         model_profile=model_profile, eng=eng)
            if time.monotonic() >= deadline:
                from .attach import AttachError
                raise AttachError("timed out waiting for the shared Aura core to start")
            time.sleep(0.05)


def _open_app_regular(profile_name: str | None = None, no_browser: bool = False,
                      test: bool = False, runtimes=None,
                      dist: Path | None = None,
                      model_profile: str | None = None,
                      eng: Path | None = None) -> AppLaunch:
    """Start (or reuse) the profile's app server; return its sign-in URL.

    --test: one ephemeral server, no lock, no browser — the e2e fixture
    provides its own runtime/home/model environment.
    """
    selected_override = model_profile or profile_name
    if test:
        owns_runtimes = runtimes is None
        if runtimes is None:
            # The e2e harness runs the CLI with an environment that points at a
            # silent scripted LLM (AI_PIPELINE, AI_CONTEXT_LENGTH, AI_BASE_URL).
            # build_agent is where default face construction lives; for the shell
            # runs done so far, showing an idle runtime composite is enough —
            # the runtime fixture's own engagement root comes with the harness.
            from ..runtime.runtimes import Runtimes
            import tempfile
            runtimes = Runtimes(Path(tempfile.mkdtemp(prefix="aura-e2e-")), selected_override)
        try:
            servers, gate, _router = launch_stack(
                profile_name, runtimes, dist=dist, model_profile=model_profile)
        except BaseException:
            if owns_runtimes:
                try:
                    runtimes.shutdown()
                except Exception:
                    pass
            raise
        port = servers[0].port
        return AppLaunch(url=f"http://127.0.0.1:{port}/open?code={gate.new_code()}",
                         port=port, reused=False, servers=servers,
                         runtimes=runtimes, gate=gate, stop_event=_router.stop_event)

    record = read_lock(profile_name, eng)
    live_pid = False
    if isinstance(record, dict):
        try:
            live_pid = _pid_alive(int(record.get("pid")))
        except (TypeError, ValueError, OSError):
            pass
    live = probe_lock(profile_name, eng)
    if live is None and live_pid:
        from .attach import AttachError
        raise AttachError(
            "Aura's local backend lock is live but its HTTP core is not healthy")
    if live is not None:
        port = int(live["port"])
        url = f"http://127.0.0.1:{port}/"
        # A CLI may have started the hidden core without ever signing a
        # browser in. A later GUI launch needs a fresh one-use sign-in,
        # not an assumption that the browser already has a cookie.
        from .attach import AttachError, read_credential
        credential = read_credential(profile_name, eng)
        if credential is not None:
            from ..runtime.remote import RemoteCore
            from urllib.parse import urlencode
            client = RemoteCore(credential=credential,
                                profile=credential.profile, workspace=None)
            reply = client.json("POST", "/api/v1/open-code", {})
            code = reply.get("code") if isinstance(reply, dict) else None
            if not isinstance(code, str) or not code:
                raise AttachError("Desktop returned an invalid browser sign-in code")
            url = url + "open?" + urlencode({"code": code})
        if not no_browser:
            open_browser(url)
        return AppLaunch(url=url, port=port, reused=True)

    owns_runtimes = runtimes is None
    if runtimes is None:
        from ..runtime.runtimes import Runtimes
        runtimes = Runtimes(eng, selected_override)
    try:
        servers, gate, _router = launch_stack(
            profile_name, runtimes, dist=dist, model_profile=model_profile)
    except BaseException:
        if owns_runtimes:
            try:
                runtimes.shutdown()
            except Exception:
                pass
        raise
    port = servers[0].port
    _router._attach_lock = None
    import os
    from .attach import AttachError, publish_credential, revoke_credential
    record = {"port": port, "pid": os.getpid(), "started": round(time.time(), 1)}
    try:
        # A connector keys its credential lookup from app.lock. Publish the
        # credential first so every probe-able lock is immediately attachable.
        publish_credential(profile_name, record, gate.attach_token)
        _write_lock(profile_name, port, os.getpid(), started=record["started"], eng=eng)
        published_lock = read_lock(profile_name, eng)
        if published_lock != record:
            raise AttachError("the app server lock changed during startup")
        # Retain only non-secret identity for generation-safe revocation.
        _router._attach_lock = record
    except BaseException:
        try:
            revoke_credential(profile_name, record)
        except Exception:
            pass
        remove_lock(profile_name, port=port, eng=eng)
        if owns_runtimes:
            try:
                runtimes.shutdown()
            except Exception:
                pass
        for server in servers:
            try:
                server.shutdown()
                server.server_close()
            except OSError:
                pass
        if _router.stop_event is not None:
            _router.stop_event.set()
        raise
    url = f"http://127.0.0.1:{port}/open?code={gate.new_code()}"
    if not no_browser:
        open_browser(url)
    return AppLaunch(url=url, port=port, reused=False, servers=servers,
                     runtimes=runtimes, gate=gate, stop_event=_router.stop_event)
