"""sandbox_os.py — the OS boundary on every system, no installs.

Gemini CLI: Seatbelt profiles or Docker/Podman. Landlock is a kernel feature
(5.13+): an unprivileged process limits itself and every child — file writes,
and TCP connect/bind from ABI 4 (UDP is not covered).

What this module adds to sandbox.py (bubblewrap → Docker): - macOS:
`sandbox-exec` with a generated profile — writes only to the project and temp
folders; network off unless allowed for the call; - Linux: Landlock in the
child before exec when bubblewrap is missing or refused — the same write
boundary; TCP off on ABI ≥ 4; - Windows: a job object for every command — the
whole process tree is killed when the command ends or times out (no stray
servers or miners); file/network boundary through Microsoft's MXC process
container when the user fetched it (sandbox_win.py), else Docker Desktop — said
plainly; - every OS: `sandbox.required` refuses to run without a boundary.
Standard library only (ctypes).
"""
from __future__ import annotations

import contextlib
import contextvars
import ctypes
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path


# ---------------------------------------------------------------- macOS --
def seatbelt_available() -> bool:
    return sys.platform == "darwin" and shutil.which("sandbox-exec") is not None


def _sb_quote(p: str) -> str:
    return '"' + str(p).replace("\\", "\\\\").replace('"', '\\"') + '"'


def seatbelt_profile(root: Path, network: bool) -> str:
    """Read everything but what holds keys; write only the project, temp and
    /dev; no way out through other programs; network off unless allowed (local
    sockets stay open — tools talk to local servers)."""
    real = os.path.realpath(str(root))
    tmp = os.path.realpath(os.environ.get("TMPDIR") or "/tmp")
    rules = [
        "(version 1)",
        "(allow default)",
        "(deny file-write*)",
        "(allow file-write* (subpath %s) (subpath %s) (subpath \"/private/tmp\") "
        "(subpath \"/private/var/folders\") (subpath \"/dev\"))" % (_sb_quote(real), _sb_quote(tmp)),
    ]
    from .sandbox import allowed_folders
    rules += ["(allow file-write* (subpath %s))" % _sb_quote(os.path.realpath(d))
              for d in allowed_folders()]
    if not network:
        rules += ["(deny network-outbound)",
                  "(allow network-outbound (remote unix-socket) (remote ip \"localhost:*\"))"]
    return "\n".join(rules + _seatbelt_hidden(Path(real)) + _seatbelt_ways_out())


# Where Docker and its Mac relatives listen (home folder, then the system's)
_DOCKER_HOME = (".docker", ".colima", ".orbstack", ".rd")
_DOCKER_SYSTEM = ("/var/run/docker.sock", "/var/run/docker.sock.raw", "/var/run/docker",
                  "/Users/Shared/.docker")


def _seatbelt_ways_out() -> list[str]:
    """What would do a command's work outside the sandbox, or hand it a key:
    opening or steering another app, the keychain (Aura's keys are there), and
    Docker, which can show a container any folder. Other local sockets stay
    open (databases, the ssh agent, which signs and never gives the key)."""
    home = Path.home()
    docker = [str(home / d) for d in _DOCKER_HOME] + list(_DOCKER_SYSTEM)
    docker = dict.fromkeys(x for p in docker for x in (p, os.path.realpath(p)))
    return ["(deny appleevent-send)",
            "(deny lsopen)",
            '(deny mach-lookup (global-name "com.apple.SecurityServer") '
            '(global-name "com.apple.securityd.xpc"))',
            "(deny file-read* file-write* (subpath %s))" % _sb_quote(str(home / "Library" / "Keychains")),
            "(deny network-outbound %s)" % " ".join(
                f"(remote unix-socket (subpath {_sb_quote(p)}))" for p in docker)]


def _seatbelt_hidden(root: Path) -> list[str]:
    """The same folders and files bubblewrap hides: keys, and Aura's own folder
    except its program, which code in the sandbox runs with. Last in the
    profile, because the last rule that matches wins. Every path is named as
    written and as it really is (/var is /private/var on a Mac)."""
    from .paths import aura_home
    from .sandbox import hidden_paths

    def named(kind: str, paths) -> str:
        both = dict.fromkeys(x for p in paths for x in (str(p), os.path.realpath(str(p))))
        return " ".join(f"({kind} {_sb_quote(p)})" for p in both)

    hidden, own = hidden_paths(), aura_home()
    rules = [f"(deny file-read* file-write* {named('subpath', hidden)})",
             # A folder above a key can't be renamed to reach it by another name
             f"(deny file-write-unlink {named('literal', {a for p in hidden for a in p.parents})})",
             f"(allow file-read-metadata {named('literal', [own])})",
             f"(allow file-read* {named('subpath', [own / 'tools', own / 'python'])})"]
    if any(Path(os.path.realpath(str(p))) in (root, *root.parents) for p in hidden):
        rules.append(f"(allow file-read* file-write* {named('subpath', [root])})")   # The project inside one
    return rules


def seatbelt_argv(cmd: str, root: Path, network: bool) -> list[str]:
    return ["sandbox-exec", "-p", seatbelt_profile(root, network), "/bin/sh", "-c", cmd]


# ---------------------------------------------------------------- Linux --
# landlock syscalls (same numbers on every architecture: generic table)
_SYS_CREATE, _SYS_ADD, _SYS_RESTRICT = 444, 445, 446
_PR_SET_NO_NEW_PRIVS = 38
_RULE_PATH_BENEATH = 1
_FS = {"execute": 1 << 0, "write_file": 1 << 1, "read_file": 1 << 2, "read_dir": 1 << 3,
       "remove_dir": 1 << 4, "remove_file": 1 << 5, "make_char": 1 << 6, "make_dir": 1 << 7,
       "make_reg": 1 << 8, "make_sock": 1 << 9, "make_fifo": 1 << 10, "make_block": 1 << 11,
       "make_sym": 1 << 12, "refer": 1 << 13, "truncate": 1 << 14}
_NET_CONNECT_TCP = 1 << 1


class _RulesetAttr(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64), ("handled_access_net", ctypes.c_uint64)]


class _PathBeneath(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


_RULE_NET_PORT = 2


class _NetPort(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("port", ctypes.c_uint64)]


def _libc():
    return ctypes.CDLL(None, use_errno=True)


def landlock_abi() -> int:
    """The kernel's Landlock version (0 = none; not Linux = 0)."""
    if not sys.platform.startswith("linux"):
        return 0
    try:
        v = _libc().syscall(_SYS_CREATE, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
        return max(0, int(v))
    except Exception:                                    # noqa: BLE001
        return 0


def _write_rights(abi: int) -> int:
    w = 0
    for k in ("write_file", "remove_dir", "remove_file", "make_char", "make_dir", "make_reg",
              "make_sock", "make_fifo", "make_block", "make_sym"):
        w |= _FS[k]
    if abi >= 2:
        w |= _FS["refer"]
    if abi >= 3:
        w |= _FS["truncate"]
    return w


def landlock_preexec(root: Path, network: bool, proxy_port: int | None = None):
    """A function for subprocess preexec_fn: the child limits itself before
    the command starts (and every child after it inherits it). proxy_port:
    with the network off, TCP may still connect to that one port (Aura's
    site-filtering proxy, netproxy.py)."""
    abi = landlock_abi()
    from .sandbox import allowed_folders
    writable = [str(Path(root).resolve()), "/tmp", "/dev", "/var/tmp", *allowed_folders()]

    def apply():
        libc = _libc()
        handled = _write_rights(abi)
        attr = _RulesetAttr(handled, _NET_CONNECT_TCP if (abi >= 4 and not network) else 0)
        size = ctypes.sizeof(_RulesetAttr) if abi >= 4 else ctypes.sizeof(ctypes.c_uint64)
        fd = libc.syscall(_SYS_CREATE, ctypes.byref(attr), ctypes.c_size_t(size), ctypes.c_uint32(0))
        if fd < 0:
            os._exit(126)
        for path in writable:
            try:
                pfd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            except OSError:
                continue
            rule = _PathBeneath(handled, pfd)
            libc.syscall(_SYS_ADD, ctypes.c_int(fd), ctypes.c_int(_RULE_PATH_BENEATH),
                         ctypes.byref(rule), ctypes.c_uint32(0))
            os.close(pfd)
        if proxy_port and abi >= 4 and not network:
            prule = _NetPort(_NET_CONNECT_TCP, proxy_port)
            libc.syscall(_SYS_ADD, ctypes.c_int(fd), ctypes.c_int(_RULE_NET_PORT),
                         ctypes.byref(prule), ctypes.c_uint32(0))
        if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
            os._exit(126)
        if libc.syscall(_SYS_RESTRICT, ctypes.c_int(fd), ctypes.c_uint32(0)) != 0:
            os._exit(126)
        os.close(fd)

    return apply, abi


# -------------------------------------------------------------- Windows --
_JOB_LIMIT_KILL_ON_CLOSE = 0x2000
_JobObjectExtendedLimitInformation = 9


def _job_for(pid: int):
    """A job object holding the process: closing it kills the whole tree."""
    if os.name != "nt":
        return None
    try:
        k32 = ctypes.windll.kernel32

        class _Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32),
                        ("SchedulingClass", ctypes.c_uint32)]

        class _Io(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class _Ext(ctypes.Structure):
            _fields_ = [("Basic", _Basic), ("Io", _Io), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _Ext()
        info.Basic.LimitFlags = _JOB_LIMIT_KILL_ON_CLOSE
        k32.SetInformationJobObject(job, _JobObjectExtendedLimitInformation,
                                    ctypes.byref(info), ctypes.sizeof(info))
        hproc = k32.OpenProcess(0x1F0FFF, False, pid)
        if not hproc or not k32.AssignProcessToJobObject(job, hproc):
            k32.CloseHandle(job)
            return None
        k32.CloseHandle(hproc)
        return job
    except Exception:                                    # noqa: BLE001
        return None


def _job_left(job) -> list[str]:
    """The programs still running in the job, by name; those about to end by
    themselves get a moment."""
    import time
    names: list[str] = []
    try:
        k32 = ctypes.windll.kernel32
        for _ in range(4):
            buf = (ctypes.c_size_t * 130)()          # Two counts, then the process ids
            if not k32.QueryInformationJobObject(job, 3, ctypes.byref(buf), ctypes.sizeof(buf), None):
                return []
            count = ctypes.cast(buf, ctypes.POINTER(ctypes.c_uint32))[1]
            names = []
            for pid in list(buf)[8 // ctypes.sizeof(ctypes.c_size_t):][:count]:
                h = k32.OpenProcess(0x1000, False, ctypes.c_uint32(pid))
                if not h:
                    continue
                room = ctypes.c_uint32(1024)
                text = ctypes.create_unicode_buffer(1024)
                if k32.QueryFullProcessImageNameW(h, 0, text, ctypes.byref(room)):
                    name = text.value.replace("/", "\\").rsplit("\\", 1)[-1]
                    if name.lower() != "conhost.exe" and name not in names:
                        names.append(name)
                k32.CloseHandle(h)
            if not names:
                return []
            time.sleep(0.1)
    except Exception:                                    # noqa: BLE001 - a note, never a failure
        return []
    return names


def _close_job(job) -> None:
    if job:
        try:
            ctypes.windll.kernel32.CloseHandle(job)      # Kills what is left of the tree
        except Exception:                                # noqa: BLE001
            pass


def run_in_job(cmd: str, timeout: float, cwd: str | None, env: dict):
    """Windows: the command and everything it starts live in one job; when
    the command ends or times out, nothing it started keeps running."""
    return run_tree(cmd, shell=True, timeout=timeout, cwd=cwd, env=env)


# ------------------------------------------- every command, every engine --
KEEP_BYTES = 5_000_000      # Per stream: the start and the end held in memory


def _read_kept(f, keep: int) -> tuple[str, int]:
    """The start and the end of an output file (its middle stays on disk
    only for as long as the command runs); and its full size."""
    f.flush()
    size = f.seek(0, os.SEEK_END)
    f.seek(0)
    if size <= keep:
        data = f.read()
    else:
        half = keep // 2
        head = f.read(half)
        f.seek(size - half)
        data = (head + f"\n[… {size - 2 * half:,} bytes of output not kept …]\n".encode()
                + f.read())
    return data.decode("utf-8", errors="replace"), size


def _stop_group(p) -> None:
    """The command and everything it started: its process group (it was
    started as the leader of a new session), TERM first, then KILL."""
    import signal
    import time
    try:
        os.killpg(p.pid, signal.SIGTERM)
    except OSError:
        return
    for _ in range(30):                          # Up to 3 s to finish cleanly
        if p.returncode is None:
            try:
                p.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                continue
        try:
            os.killpg(p.pid, 0)                  # Anyone left in the group?
        except OSError:
            return
        time.sleep(0.1)
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        pass


class Stopped(subprocess.TimeoutExpired):
    """The user stopped the task while this command ran (Ctrl+C / Esc / /kill)."""


# set by the chat screen when the user stops the task; a running command ends at once
import threading as _threading
import contextvars as _contextvars
STOP = _threading.Event()
# why STOP is set: "task" (Esc / Ctrl+C: the task ends) or "message" (Shift+Enter
# while Aura works: this step ends so the user's new message is read now)
STOP_WHY = {"why": "task"}
# a background helper has its own stop: the user stopping the task does not
# reach work running in its context (set once at the start of its thread)
_DETACHED = _contextvars.ContextVar("aura_stop_detached", default=False)


# The desktop runs several chats at once: each chat's thread sets its own stop
# here, so stopping one chat never ends another chat's command
CHAT_STOP = _contextvars.ContextVar("aura_chat_stop", default=None)


def task_stop() -> _threading.Event:
    """The stop of the task this code works for."""
    return CHAT_STOP.get() or STOP


def stop_requested() -> bool:
    """The user stopped the task — not counted inside a background helper."""
    return task_stop().is_set() and not _DETACHED.get()


def detach_from_user_stop() -> None:
    """Call at the start of a background helper's thread."""
    _DETACHED.set(True)


# A command past its time limit is moved to the background instead of being
# killed: run_command sets HANDOFF to the process list's taker; run_tree then
# writes the output to named files the taker can follow, and on the time limit
# hands the running command over (adopt) and raises MovedToBackground with what
# to tell the model. Without a taker (or with an engine's own cleanup, e.g. a
# container) a time limit still stops it.
HANDOFF = _contextvars.ContextVar("aura_cmd_handoff", default=None)


class MovedToBackground(Exception):
    """The command is still running, now as a background process."""

    def __init__(self, text: str):
        super().__init__(text)
        self.text = text


def run_tree(cmd, *, shell: bool, timeout: float, cwd: str | None, env: dict,
             preexec_fn=None, on_timeout=None, keep: int = KEEP_BYTES):
    """Run one command the way every engine does: its output goes to files
    as it comes (Aura's memory stays the same however much it prints); it
    runs in its own process group (POSIX) or job (Windows); when it ends, is
    stopped or times out, nothing it started keeps running. on_timeout runs
    after the stop (an engine's own cleanup, e.g. a container). Returns a
    CompletedProcess whose .out_bytes is the real size of the output."""
    import tempfile
    taker = HANDOFF.get() if on_timeout is None else None
    if taker is not None:
        # named files the taker can follow if the command outlives its limit
        taker.dir.mkdir(parents=True, exist_ok=True)
        _fo = tempfile.NamedTemporaryFile(dir=taker.dir, prefix="cmd-", suffix=".out", delete=False)
        _fe = tempfile.NamedTemporaryFile(dir=taker.dir, prefix="cmd-", suffix=".err", delete=False)
    else:
        _fo, _fe = tempfile.TemporaryFile(), tempfile.TemporaryFile()
    moved = False
    try:
        return _run_tree_in(cmd, shell, timeout, cwd, env, preexec_fn, on_timeout, keep,
                            _fo, _fe, taker)
    except MovedToBackground:
        moved = True
        raise
    finally:
        for f in (_fo, _fe):
            try:
                f.close()
            except OSError:
                pass
            if taker is not None and not moved:
                try:
                    os.unlink(f.name)
                except OSError:
                    pass


def _show_last_line(fo, fe, cmd) -> None:
    """The newest line the running command printed, shown live in the chat
    (its output goes to named files while a taker is set)."""
    try:
        from .stopping import progress
        last = ""
        for f in (fo, fe):
            with open(f.name, "rb") as r:
                r.seek(0, 2)
                n = r.tell()
                r.seek(max(0, n - 4096))
                tail = r.read().decode("utf-8", "replace").replace("\r", "\n")
            lines = [ln.strip() for ln in tail.split("\n") if ln.strip()]
            if lines:
                last = lines[-1]
        try:
            from .tools.process import _short
            c = _short(cmd if isinstance(cmd, str) else " ".join(map(str, cmd)))
        except Exception:                            # noqa: BLE001
            c = " ".join(str(cmd).split())
        progress(f"$ {c[:50]}{'…' if len(c) > 50 else ''}"
                 + (f"  ▸ {last[:200]}" if last else "  (no output yet)"))
    except Exception:                                # noqa: BLE001 - a view, never a failure
        pass


def _run_tree_in(cmd, shell, timeout, cwd, env, preexec_fn, on_timeout, keep, fo, fe, taker):
    """run_tree's body: fo/fe are the open output files."""
    kw = dict(stdout=fo, stderr=fe, stdin=subprocess.DEVNULL, cwd=cwd, env=env, shell=shell)
    if os.name == "nt":
        p = subprocess.Popen(cmd, **kw)
        job = _job_for(p.pid)
    else:
        p = subprocess.Popen(cmd, start_new_session=True, preexec_fn=preexec_fn, **kw)
        job = None
    stopped_names: list[str] = []
    try:
        import time as _time
        end = _time.monotonic() + timeout
        shown = _time.monotonic()
        while True:
            try:
                p.wait(timeout=max(0.01, min(0.25, end - _time.monotonic())))
                if job is not None:
                    stopped_names = _job_left(job)
                break
            except subprocess.TimeoutExpired:
                if taker is not None and _time.monotonic() - shown >= 1.0:
                    shown = _time.monotonic()
                    _show_last_line(fo, fe, cmd)      # Its newest line, live in the chat
                if stop_requested():
                    raise Stopped(cmd, timeout) from None
                if _time.monotonic() >= end:
                    raise
    except subprocess.TimeoutExpired as _te:
        if taker is not None and not isinstance(_te, Stopped):
            fo.flush()
            fe.flush()
            said = taker.adopt(p, Path(fo.name), Path(fe.name), job, cmd, timeout)
            if said:
                job = None                       # The process list owns it now
                raise MovedToBackground(said) from None
        if os.name == "nt":
            _close_job(job)
            job = None
            p.kill()
        else:
            _stop_group(p)
        p.wait()
        if on_timeout is not None:
            try:
                on_timeout()
            except Exception:                    # noqa: BLE001
                pass
        raise
    finally:
        if job is not None:
            _close_job(job)                      # What it left running ends with it
    left = bool(stopped_names)
    if os.name != "nt":
        try:                                     # Anything it started still there?
            os.killpg(p.pid, 0)
            left = True
            _stop_group(p)
        except OSError:
            pass
    out, n_out = _read_kept(fo, keep)
    err, n_err = _read_kept(fe, keep)
    done = subprocess.CompletedProcess(cmd, p.returncode, out, err)
    done.out_bytes = n_out + n_err
    done.left_running = left
    done.stopped_names = stopped_names
    return done


# ---------------------------------------------------------------- shared --
_ONLY_BOXED: contextvars.ContextVar = contextvars.ContextVar("aura_only_boxed", default=False)


@contextlib.contextmanager
def only_boxed(want: bool):
    """While this is open, a command that can't be held in a sandbox isn't run:
    the user asked for a sandbox, so falling back to none would be a lie."""
    token = _ONLY_BOXED.set(bool(want))
    try:
        yield
    finally:
        _ONLY_BOXED.reset(token)


def required() -> bool:
    """Refuse to run a command without an OS boundary: the sandbox.required
    setting, or this command was asked to run in a sandbox."""
    if _ONLY_BOXED.get():
        return True
    try:
        from .options import get
        return bool(get("sandbox.required"))
    except Exception:                                    # noqa: BLE001
        return False


def weaker_box() -> str:
    """Linux without the strong box: what that means here, in plain words. Else ''."""
    from .sandbox import _SANDBOX_DISABLED, bwrap_available, bwrap_works, docker_available
    if not sys.platform.startswith("linux") or os.environ.get("AURA_SANDBOX") == _SANDBOX_DISABLED \
            or bwrap_works():
        return ""
    fix = ("Your system does not let the stronger one (bubblewrap) start." if bwrap_available()
           else "Installing bubblewrap gives you the stronger one.")
    abi = landlock_abi()
    if abi:
        return ("Commands run in Linux's simpler safe box here: they can change only this project and "
                "the temp folder, but can read your other files"
                + ("" if abi >= 4 else " and use the internet") + ". " + fix)
    return "" if docker_available() else "Commands run without a safe box on this computer. " + fix


def weaker_box_once() -> str:
    """weaker_box(), the first time on this computer only."""
    text = weaker_box()
    if not text:
        return ""
    from .paths import aura_home
    told = aura_home() / ".linux-box-told"
    if told.exists():
        return ""
    told.parent.mkdir(parents=True, exist_ok=True)
    told.touch()
    return text


def describe() -> str:
    """What protects commands on this machine (for doctor and the notice)."""
    from .sandbox import bwrap_available, bwrap_works, docker_available
    if seatbelt_available():
        return "macOS Seatbelt (writes: project + temp; network off unless allowed)"
    if sys.platform.startswith("linux") and bwrap_works():
        return "bubblewrap (writes: project + /tmp; network off unless allowed)"
    abi = landlock_abi()
    if abi:
        return (f"Landlock v{abi} (writes: project + temp; "
                + ("TCP off unless allowed)" if abi >= 4 else "network NOT limited — kernel too old)")
                + (" — bubblewrap, the stronger one, is installed, but this system does not let it start"
                   if bwrap_available() else ""))
    if os.name == "nt":
        from . import sandbox_win as SW
        if SW.ready():
            return ("Windows process container, Microsoft MXC (writes: project + temp; "
                    "network off unless allowed)")
    if docker_available():
        return "Docker (project mounted; network off unless allowed)"
    if os.name == "nt":
        from . import sandbox_win as SW
        return ("a Windows job object only (every process the command starts is stopped "
                "with it) — no file/network boundary: "
                + ("'aura setup safety' can get Microsoft's process container (MXC), "
                   "or start Docker Desktop" if SW.offered() else "start Docker Desktop for one"))
    return f"none on {platform.system()} — commands run with your own rights"
