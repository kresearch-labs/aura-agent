"""cronops.py — local cron + hooks (zero infra, engagement-native).

Cron: a jsonl job store in the engagement root (engagement/cron.jsonl). Jobs
run UNATTENDED through the SAME harness — a cron run is a headless chat turn
(build_agent → loop.run against a fresh session in the job's own delegate-style
dir). Delivery: terminal log first (messaging gateways are adapter territory).
One-shot (`at`) and interval jobs; `aura cron list|add|run|remove`.

Hooks: user scripts wired at mediator audit points — tool_start / tool_done /
compact. A hook is an executable script receiving a JSON event on stdin; exit
code 2 BLOCKS the call (Violation), exit 0 allows, stdout of hook_tool_done can
MUTATE the recorded result note (append-only audit note, never the tool's
return value).

Natural language: `aura cron add "every morning at 9: sweep the output directory"` —
read by when.py: exactly, or refused with a question (never guessed).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

CRON_FILE = "cron.jsonl"
HOOK_EVENTS = ("tool_start", "tool_done", "compact")


# ------------------------------------------------------------------ store --
def _cron_path(eng: Path) -> Path:
    return Path(eng) / CRON_FILE


_OTHER_FOLDERS = "cron_folders.json"


def _remember_folder(eng: Path) -> None:
    """Old single-folder projects keep their notes in the project itself,
    outside the profile's projects/ folder, so `cron watch` can't find them
    by scanning. Remember any such folder that has jobs (never raises)."""
    try:
        from .paths import no_project_dir, profile_dir
        f = Path(eng).resolve()
        if f == no_project_dir().resolve():
            return
        try:
            f.relative_to((profile_dir() / "projects").resolve())
            return                        # Found by the normal scan
        except ValueError:
            pass
        reg = profile_dir() / _OTHER_FOLDERS
        known = json.loads(reg.read_text(encoding="utf-8"))             if reg.exists() else []
        if str(f) not in known:
            reg.parent.mkdir(parents=True, exist_ok=True)
            reg.write_text(json.dumps(known + [str(f)], indent=1),
                           encoding="utf-8")
    except (OSError, ValueError, TypeError) as _e:
        from .eventlog import log_swallowed
        log_swallowed("cron.remember_folder", _e)


def load_jobs(eng: Path) -> list[dict]:
    p = _cron_path(eng)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    if out:
        _remember_folder(eng)        # Jobs made before folders were remembered
    return out


def save_jobs(eng: Path, jobs: list[dict]) -> None:
    """The whole list at once — a reader (or a crash) never meets half a file."""
    p = _cron_path(eng)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=CRON_FILE + ".", suffix=".tmp", dir=p.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for j in jobs:
                f.write(json.dumps(j, ensure_ascii=False, sort_keys=True) + "\n")
        for left in range(20, -1, -1):
            try:
                os.replace(tmp, p)
                break
            except PermissionError:            # Windows: someone is reading it
                if not left:
                    raise
                time.sleep(0.05)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


@contextmanager
def _changing(eng: Path):
    """The jobs, to change: the scheduler, the desktop and a terminal can all
    be writing, and nobody's change may get lost."""
    from . import save_file
    with save_file.lock(_cron_path(eng)):
        jobs = load_jobs(eng)
        yield jobs
        save_jobs(eng, jobs)


HISTORY = 20                    # Runs remembered per job


def add_job(eng: Path, task: str, schedule: dict,
            job_id: str | None = None, before: str = "") -> dict:
    """schedule = {"kind": "interval", "seconds": N} |
    {"kind": "daily", "hh": H, "mm": M[, "days": [0=Monday …]]} |
    {"kind": "once", "at_ts": T}. before: what Aura looks up by itself for a
    ready-made job (blueprints.BEFORE)."""
    with _changing(eng) as jobs:
        used = {j.get("id") for j in jobs}
        n = int(time.time() * 1000)
        while f"job-{n}" in used:
            n += 1
        job = {"id": job_id or f"job-{n}",
               "task": task, "schedule": schedule,
               "created_ts": round(time.time(), 3),
               "last_run_ts": None, "runs": 0, "status": "active"}
        if before:
            job["before"] = before
        jobs.append(job)
    _remember_folder(eng)
    return job


def remove_job(eng: Path, job_id: str) -> bool:
    if get_job(eng, job_id) is None:
        return False
    with _changing(eng) as jobs:
        jobs[:] = [j for j in jobs if j.get("id") != job_id]
    return True


def get_job(eng: Path, job_id: str) -> dict | None:
    for j in load_jobs(eng):
        if j.get("id") == job_id:
            return j
    return None


def _update(eng: Path, job_id: str, change) -> dict | None:
    """Change one job where it is now, not where a caller last saw it."""
    with _changing(eng) as jobs:
        job = next((j for j in jobs if j.get("id") == job_id), None)
        if job is not None:
            change(job)
    return job


def set_paused(eng: Path, job_id: str, paused: bool) -> bool:
    def change(j):
        j["status"] = "paused" if paused else "active"
        j.pop("paused", None)
        if not paused:
            j["changed_ts"] = round(time.time(), 3)   # A time missed while paused stays missed
    return _update(eng, job_id, change) is not None


def edit_job(eng: Path, job_id: str, task: str, schedule: dict) -> dict | None:
    def change(j):
        if schedule != j.get("schedule"):
            j["schedule"] = schedule
            j["changed_ts"] = round(time.time(), 3)
        j["task"] = task
    return _update(eng, job_id, change)


def mark_run(eng: Path, job_id: str, ok: bool, note: str = "",
             chat_id: str = "", secs: float | None = None) -> None:
    def change(j):
        now = round(time.time(), 3)
        j["last_run_ts"] = now
        j["runs"] = int(j.get("runs", 0)) + 1
        j["last_status"] = "ok" if ok else "failed"
        j["last_note"] = note[:200]
        if chat_id:
            j["last_chat_id"] = chat_id
        else:
            j.pop("last_chat_id", None)
        j.pop("running", None)
        j.pop("waiting", None)
        j["history"] = (j.get("history") or [])[-(HISTORY - 1):] + [
            {"ts": now, "ok": bool(ok), "note": note[:200], "chat_id": chat_id,
             "secs": None if secs is None else round(secs, 1)}]
    _update(eng, job_id, change)


def running_now(job: dict) -> bool:
    """Is this job running, here or in another Aura process?"""
    r = job.get("running")
    if not isinstance(r, dict):
        return False
    from .running import alive
    try:
        return alive(int(r.get("pid") or 0))
    except (TypeError, ValueError):
        return False


# ----------------------------------------------------- natural language ----
def parse_schedule(text: str) -> tuple[dict, str]:
    """Words → (schedule, the task). ValueError when the words don't say
    clearly when: a schedule is never guessed."""
    from .when import UNSURE, read
    sched, task = read(text)
    if sched is None:
        raise ValueError(UNSURE)
    return sched, task


def is_paused(job: dict) -> bool:
    """Read the canonical status, honoring old Desktop boolean-paused records."""
    return job.get("status") == "paused" or bool(job.get("paused"))


def _slots(s: dict, now: float, days: range):
    """The set times of a daily / chosen-days job, `days` away from today."""
    lt = time.localtime(now)
    for d in days:
        ts = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + d, s["hh"], s["mm"], 0, 0, 0, -1))
        if s.get("days") is None or time.localtime(ts).tm_wday in s["days"]:
            yield ts


def _since(job: dict) -> float:
    """Only times after this count: the last run, or when it was made or changed."""
    return max(float(job.get(k) or 0) for k in ("last_run_ts", "created_ts", "changed_ts"))


def _slot_due(job: dict, now: float) -> float | None:
    """Today's set time, when it has passed and wasn't run. A computer that was
    off then runs it late the same day; older ones are left out."""
    slot = next(_slots(job["schedule"], now, range(0, 1)), None)
    return slot if slot is not None and _since(job) < slot <= now else None


def due(job: dict, now: float | None = None) -> bool:
    """Is this job due to run? (pure predicate, clock injectable)"""
    now = now if now is not None else time.time()
    if is_paused(job):
        return False
    s = job.get("schedule", {})
    last = job.get("last_run_ts")
    if s.get("kind") == "interval":
        return last is None or (now - last) >= float(s["seconds"])
    if s.get("kind") == "daily":
        return _slot_due(job, now) is not None
    if s.get("kind") == "once":
        at = float(s.get("at_ts", 0))
        return now >= at and (last is None or last < at)
    return False


def next_run_ts(job: dict, now: float | None = None) -> float | None:
    """When the job runs next (None: paused, or a one-time job already run)."""
    now = now if now is not None else time.time()
    if is_paused(job):
        return None
    s, last = job.get("schedule", {}), job.get("last_run_ts")
    if s.get("kind") == "interval":
        return now if last is None else float(last) + float(s["seconds"])
    if s.get("kind") == "daily":
        late = _slot_due(job, now)
        return late if late is not None else \
            next((t for t in _slots(s, now, range(0, 9)) if t > now), None)
    if s.get("kind") == "once":
        at = float(s.get("at_ts", now))
        return None if last is not None and last >= at else at
    return None


def schedule_words(s: dict) -> str:
    """A schedule as a person would say it."""
    if s.get("kind") == "interval":
        sec = int(s.get("seconds", 0))
        for n, w in ((604800, "week"), (86400, "day"), (3600, "hour"), (60, "minute")):
            if sec % n == 0:
                k = sec // n
                return f"every {w}" if k == 1 else f"every {k} {w}s"
        return f"every {sec} s"
    if s.get("kind") == "daily":
        days, at = s.get("days"), f"{s['hh']:02d}:{s['mm']:02d}"
        if days is None:
            return f"every day at {at}"
        if days == [0, 1, 2, 3, 4]:
            return f"every weekday at {at}"
        from .when import DAYS
        return "every " + ", ".join(DAYS[d].capitalize() for d in days) + f" at {at}"
    if s.get("kind") == "once":
        return "once, " + time.strftime("%a %d %b %H:%M", time.localtime(float(s.get("at_ts", 0))))
    return str(s)


def when_words(ts: float | None, now: float | None = None) -> str:
    """'in 3h 10m' · 'now' · 'overdue 25m' for a next-run time."""
    if ts is None:
        return "—"
    d = ts - (now if now is not None else time.time())
    late = d < -60
    m = int(abs(d) // 60)
    span = (f"{m // 1440}d {m % 1440 // 60}h" if m >= 1440 else
            f"{m // 60}h {m % 60}m" if m >= 60 else f"{m}m")
    if abs(d) <= 60:
        return "now"
    return f"overdue {span}" if late else f"in {span}"


# --------------------------------------------------------------- the run --
def run_job(eng: Path, job_id: str, profile_name: str | None = None,
            max_steps: int | None = None, profile=None) -> dict:
    """Headless run: the SAME harness (build_agent → fresh session →
    loop.run). Terminal log IS the delivery (generic-first). `profile`
    injects a resolved ProviderProfile (tests); profile_name resolves
    from the profile store (operators). A job that can't start or breaks is
    recorded as failed and tried again at its next time."""
    job = get_job(eng, job_id)
    if job is None:
        return {"ok": False, "error": f"unknown job {job_id}", "job_id": job_id}
    key, began = (str(eng), job_id), time.time()
    mine = []

    def claim(j):               # Looked at and taken in one go: never twice at once
        if not running_now(j):
            j["running"] = {"since": round(began, 3), "pid": os.getpid()}
            j.pop("waiting", None)
            mine.append(True)
    _update(eng, job_id, claim)
    if not mine:
        return {"ok": False, "error": "it is running already", "job_id": job_id, "busy": True}
    _HERE.add(key)
    try:
        return _run_job(eng, job, began, profile_name, profile)
    except Exception as e:                        # noqa: BLE001 - one bad job never stops the others
        from .eventlog import log_swallowed
        log_swallowed("cron.run_job", e)
        why = f"it couldn't run: {str(e)[:160] or type(e).__name__}"
        mark_run(eng, job_id, False, why, secs=time.time() - began)
        return {"ok": False, "job_id": job_id, "steps": 0, "error": why, "summary": why}
    finally:
        _HERE.discard(key)
        _WAITING.discard(key)
        _update(eng, job_id, lambda j: (j.pop("running", None), j.pop("waiting", None)))


_HERE: set = set()              # (notebook, job) running in this process
_WAITING: set = set()           # … of them, waiting for the person's yes


def running_here() -> bool:
    return bool(_HERE)


def _run_job(eng: Path, job: dict, began: float, profile_name, profile) -> dict:
    from .cli import build_agent
    from .sessions import new_session
    job_id = job["id"]
    if profile is not None:
        built = build_agent(eng, profile_name)
        profile = profile if profile else built[0]
        profile_obj, m, loop = profile, built[1], built[2]
        # rebuild the loop's LLM with the injected profile
        from .llm import LLMClient
        loop.llm = LLMClient(profile_obj)
    else:
        profile_obj, m, loop = build_agent(eng, profile_name)
    from .surfaces import gate_mediator
    gate_mediator(m, "cron")
    # Nobody is at the keyboard: a call that needs approval stops the job and
    # waits for `aura approve|reject <id>`
    from .approvals import shown_args, waiting_approver
    ask = waiting_approver(eng)

    def approver(request: dict) -> str:
        _update(eng, job_id, lambda j: j.update(waiting={
            "id": request.get("id", ""), "tool": request.get("tool", ""),
            "target": str(request.get("target") or "")[:300], "why": str(request.get("why") or "")[:300],
            "args": shown_args(request.get("args") or {})}))
        _WAITING.add((str(eng), job_id))
        try:
            return ask(request)
        finally:
            _WAITING.discard((str(eng), job_id))
            _update(eng, job_id, lambda j: j.pop("waiting", None))
    approver.ttl_s = ask.ttl_s
    m.approver = approver
    session = new_session(eng / "sessions", f"cron-{job_id}")
    state: dict = {}
    task = job["task"]
    if job.get("before"):
        from .blueprints import looked_up
        task += looked_up(job["before"], eng)
    try:
        rec = loop.run(session, task,
                       kill_check=lambda: state.get("killed", False))
    finally:
        # the runner lives for days: what this job started ends with the job
        reg = getattr(m, "_procs", None)
        if reg is not None:
            reg.close()
    # A run that ended cleanly but without the files its task names is not "ok"
    missing = list(getattr(rec, "gate_missing", None) or [])
    ok = rec.error is None and not missing
    _why = rec.error or (f"missing deliverables: {', '.join(missing)}"
                         if missing else "")
    mark_run(eng, job_id, ok, _why or rec.content or "", chat_id=session.id,
             secs=time.time() - began)
    # 3.11: deliver the result to any configured gateway channels
    try:
        from .gateway import _config, deliver_message
        gw_cfg = _config(eng)
        summary = (_why or rec.content or "")[:1500]
        for ch in ("telegram", "discord", "slack", "webhook"):
            if gw_cfg.get(ch):
                deliver_message(f"cron {job_id}: "
                                f"{'ok' if ok else 'FAILED'}\n{summary}",
                                ch, eng=eng)
    except Exception:
        pass  # Delivery is best-effort; the run result is primary
    return {"ok": ok, "job_id": job_id, "steps": rec.step,
            "summary": (_why or rec.content or "")[:400],
            "session": str(session.path)}


def run_due(eng: Path, profile_name: str | None = None,
            profile=None) -> list[dict]:
    """Scheduler tick: run every active due job. Returns per-job results."""
    results = []
    for j in load_jobs(eng):
        if j.get("status") != "active" or not due(j) or running_now(j):
            continue
        results.append(run_job(eng, j["id"], profile_name, profile=profile))
    return results


def cron_notebooks() -> list[Path]:
    """Every notebook of the active profile that has scheduled jobs — the
    profile's projects plus the no-project notebook."""
    from .paths import no_project_dir, profile_dir
    out = [p for p in sorted((profile_dir() / "projects").glob("*"))
           if (p / CRON_FILE).exists()]
    if (no_project_dir() / CRON_FILE).exists():
        out.append(no_project_dir())
    # old single-folder projects, remembered when their jobs were made
    try:
        reg = profile_dir() / _OTHER_FOLDERS
        for f in (json.loads(reg.read_text(encoding="utf-8"))
                  if reg.exists() else []):
            p = Path(f)
            if (p / CRON_FILE).exists() and p not in out:
                out.append(p)
    except (OSError, ValueError, TypeError) as _e:
        from .eventlog import log_swallowed
        log_swallowed("cron.other_folders", _e)
    return out


def _beat_file() -> Path:
    from .paths import profile_dir
    return profile_dir() / "cron_watch.alive"


def beat() -> None:
    """The watcher says it's alive (setup's background check reads it)."""
    try:
        p = _beat_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"at": time.time(), "pid": os.getpid()}), encoding="utf-8")
    except OSError:
        pass


def watcher_alive(within_s: float = 180.0) -> dict | None:
    """The last heartbeat if a watcher wrote one recently, else None."""
    try:
        d = json.loads(_beat_file().read_text(encoding="utf-8"))
        return d if time.time() - float(d.get("at", 0)) <= within_s else None
    except (OSError, ValueError):
        return None


def watch(on_result, tick_s: float = 60.0, once: bool = False) -> int:
    """The scheduler: every tick, run the due jobs of every project of the
    profile. Nothing else runs scheduled jobs — this (or an OS scheduler
    calling `aura cron run`) has to be running. Returns jobs run."""
    try:
        return _watch(on_result, tick_s, once)
    finally:
        try:                    # Off is off at once, not when the last sign gets old
            if json.loads(_beat_file().read_text(encoding="utf-8")).get("pid") == os.getpid():
                _beat_file().unlink()
        except (OSError, ValueError):
            pass


def stop_watcher() -> bool:
    """Ask this profile's running watcher to end (after the job it is on)."""
    w = watcher_alive()
    if not w or not w.get("pid"):
        return False
    from .running import ask_stop
    ask_stop(int(w["pid"]))
    return True


def _watch(on_result, tick_s: float, once: bool) -> int:
    from .running import stop_requested
    done: list = []
    threads: dict = {}

    def work(nb, job_id):
        r = run_job(nb, job_id)
        done.append(job_id)
        try:
            on_result(nb, r)
        except Exception as e:                    # noqa: BLE001
            from .eventlog import log_swallowed
            log_swallowed("cron.on_result", e)

    while True:
        beat()
        for nb in cron_notebooks():
            for j in load_jobs(nb):
                key = (str(nb), j.get("id"))
                if key in threads and threads[key].is_alive():
                    continue
                if j.get("status") != "active" or not due(j) or running_now(j):
                    continue
                t = threads[key] = threading.Thread(target=work, args=(nb, j["id"]), daemon=True,
                                                    name=f"cron:{j['id']}")
                t.start()
                # One after the other — but a job that waits for a yes doesn't
                # hold up the rest
                ticks = 0
                while t.is_alive() and key not in _WAITING:
                    t.join(1)
                    ticks += 1
                    if ticks % 30 == 0:
                        beat()
        if once:
            for t in threads.values():
                t.join()
            return len(done)
        for _ in range(int(tick_s)):
            if stop_requested():
                return len(done)
            time.sleep(1)


# ------------------------------------------------------------------ hooks --
def _hook_dirs(eng: Path) -> list[Path]:
    """Project hooks dir shadows the profile's (profiles/<name>/hooks)."""
    from .paths import profile_path
    dirs = [profile_path("hooks")]
    dirs.append(Path(eng) / "hooks")
    return [d for d in dirs if d.is_dir()]


def hook_scripts(eng: Path, event: str) -> list[Path]:
    """The scripts an event runs, in order: hooks/<event>.* and hooks/<event>/*."""
    out: list[Path] = []
    for d in _hook_dirs(eng):
        out.extend(p for p in sorted(d.glob(f"{event}.*")) if p.is_file())
        if (d / event).is_dir():
            out.extend(p for p in sorted((d / event).iterdir()) if p.is_file())
    return list(dict.fromkeys(out))


def hooks_state_path(eng: Path, workspace: Path | None = None) -> Path:
    """The one per-workspace switch store shared by Library and execution."""
    from .paths import workspace_for
    root = Path(workspace) if workspace is not None else workspace_for(Path(eng))
    return root / ".aura-hooks.json"


def hook_lock_path(path: Path) -> Path:
    """Its lock, in Aura's own folder: nothing extra lands in the project."""
    import hashlib
    from .paths import aura_home
    name = hashlib.sha256(os.path.normcase(str(Path(path).resolve())).encode()).hexdigest()[:16]
    return aura_home() / "locks" / f"hooks-{name}.lock"


class HookStateError(RuntimeError):
    """The persisted hook switches cannot safely be interpreted."""


@contextmanager
def _hook_state_lock(path: Path):
    """Serialize switch changes and launch checks across CLI/Desktop processes."""
    lock_path = hook_lock_path(path)
    fd = None
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as error:
        raise HookStateError(f"hook lock is unavailable: {lock_path}: {error}") from error
    locked = False
    try:
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError as error:
            raise HookStateError(f"hook lock failed: {lock_path}: {error}") from error
        locked = True
        yield
    finally:
        try:
            if locked:
                if os.name == "nt":
                    import msvcrt
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _read_hooks_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}                         # Legacy default: hooks are enabled.
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise HookStateError(f"hook state is unreadable: {path}: {error}") from error
    if not isinstance(state, dict):
        raise HookStateError(f"hook state is not a JSON object: {path}")
    for event, value in state.items():
        if event in HOOK_EVENTS and type(value) is not bool:
            raise HookStateError(
                f"hook switch {event!r} is not a boolean: {path}")
    return state


def _write_hooks_state(path: Path, state: dict) -> None:
    """Persist one complete restrictive state image with crash-safe replacement."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp",
                                    dir=path.parent)
    tmp = Path(temporary)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(state, out, indent=1)
            out.flush()
            os.fsync(out.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass                          # Best effort on filesystems without POSIX modes.
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        if os.name != "nt":
            try:
                directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            except OSError:
                pass                      # Some filesystems cannot fsync directories.
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def hooks_state(eng: Path, workspace: Path | None = None) -> dict:
    path = hooks_state_path(eng, workspace)
    with _hook_state_lock(path):
        return _read_hooks_state(path)


def set_hook_enabled(eng: Path, event: str, on: bool,
                     workspace: Path | None = None) -> dict:
    if event not in HOOK_EVENTS:
        raise ValueError(f"no such hook event: {event}")
    path = hooks_state_path(eng, workspace)
    with _hook_state_lock(path):
        state = _read_hooks_state(path)
        state[event] = bool(on)
        _write_hooks_state(path, state)
    return state


def run_hooks(eng: Path, event: str, payload: dict) -> dict:
    """Fire user scripts for an event. Event payload → stdin JSON.
    Exit 0 = allow; exit 2 = BLOCK (caller turns it into a Violation);
    any other exit = logged, non-blocking (a broken hook must not kill
    the loop). stdout of tool_done hooks can append an audit note.
    Returns {ran, blocked, note}."""
    if event not in HOOK_EVENTS:
        return {"ran": 0, "blocked": False, "note": None, "reason": None}
    try:
        enabled = hooks_state(eng).get(event, True)
    except HookStateError as error:
        # A corrupt switch file is not an absent switch file. In particular,
        # tool_start must deny the tool when its execution controls are unknown.
        return {"ran": 0, "blocked": True, "note": None,
                "reason": f"hook state failed closed: {error}",
                "error": str(error)}
    if not enabled:
        return {"ran": 0, "blocked": False, "note": None, "reason": None}
    body = json.dumps({"event": event, **payload}, ensure_ascii=False,
                      default=str).encode()
    ran = 0
    blocked = False
    note = None
    reason = None
    for script in hook_scripts(eng, event):
        cmd = hook_command(script)
        if cmd is None:
            continue
        state_path = hooks_state_path(eng)
        try:
            # The enabled check and process creation are one launch
            # decision. Once communicate() starts, the lock is released:
            # disable may finish and this process may finish naturally,
            # but no subsequent script can pass the next enabled check.
            with _hook_state_lock(state_path):
                if not _read_hooks_state(state_path).get(event, True):
                    break
                process = subprocess.Popen(
                    cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, cwd=str(eng))
        except HookStateError as error:
            return {"ran": ran, "blocked": True, "note": note,
                    "reason": f"hook state failed closed: {error}",
                    "error": str(error)}
        except Exception:
            continue                  # Broken hook ≠ loop death
        ran += 1
        try:
            stdout, stderr = process.communicate(input=body, timeout=10)
        except Exception:
            if process.poll() is None:
                process.kill()
            process.communicate()
            continue                  # Broken hook ≠ loop death
        if process.returncode == 2:
            blocked = True
            # what the hook said is why — the model is told
            said = (stderr or stdout or b"").decode(
                "utf-8", errors="replace").strip()
            reason = reason or (said[:300] or f"{script.name} exit 2")
        elif event == "tool_done" and process.returncode == 0 and stdout:
            try:
                note = json.loads(stdout.decode()).get("note")
            except Exception:
                note = stdout.decode("utf-8", errors="replace")[:200]
    return {"ran": ran, "blocked": blocked, "note": note, "reason": reason}


def hook_command(script: Path) -> list[str] | None:
    """2.9: how to run a hook script on this OS — by its type, so a .py or
    .ps1 hook works on Windows too (running the file directly only works
    for POSIX executables). None = not runnable here."""
    import shutil
    import sys
    if not script.is_file():
        return None
    ext = script.suffix.lower()
    if ext == ".py":
        return [sys.executable, str(script)]
    if ext == ".ps1":
        ps = shutil.which("pwsh") or shutil.which("powershell")
        return [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                str(script)] if ps else None
    if ext in (".cmd", ".bat"):
        return ["cmd", "/c", str(script)] if os.name == "nt" else None
    if ext == ".sh":
        sh = shutil.which("bash") or shutil.which("sh")
        return [sh, str(script)] if sh else None
    if ext == ".exe" or (os.name != "nt" and os_access(script)):
        return [str(script)]
    return None


def os_access(script: Path) -> bool:
    return os.access(script, os.X_OK)


# ------------------------------------------------- mediator hook points --
def register_hook_points(mediator, eng: Path) -> None:
    """2.9: hooks now live inside Mediator.execute (the one door) — this just
    switches them on for a workspace.
    """
    mediator.hooks_root = Path(eng)
