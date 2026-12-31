"""Scheduled jobs, blueprints and runner routes (B.17)."""

from __future__ import annotations

import json
from pathlib import Path

from .errors import Refused


def _json(h, code: int, payload: dict) -> None:
    h.answer(code, json.dumps(payload, default=str).encode("utf-8"),
             "application/json; charset=utf-8")


def _eng(app) -> Path:
    return Path(app.runtimes.eng)


def _row(app, job: dict) -> dict:
    from ..cronops import is_paused, next_run_ts, running_now, schedule_words, when_words
    status = job.get("last_status")
    running = running_now(job)
    return {
        "id": job.get("id", ""),
        "task": job.get("task", ""),
        "paused": is_paused(job),
        "when": schedule_words(job.get("schedule", {})),
        "schedule": job.get("schedule", {}),
        "next": when_words(next_run_ts(job)),
        "last": job.get("last_note") or job.get("last", ""),
        "last_ok": ((status == "ok") if status in ("ok", "failed")
                    else job.get("last_ok")),
        "last_ts": job.get("last_run_ts"),
        "chat_id": job.get("last_chat_id", ""),
        "running": running,
        "waiting": job.get("waiting") if running else None,
        "history": list(reversed(job.get("history") or [])),
    }


def jobs_list(h, app, query) -> None:  # GET jobs
    from ..cronops import cron_notebooks, load_jobs
    eng = _eng(app)
    rows = [_row(app, j) for j in load_jobs(eng)]
    others = sum(len(load_jobs(nb)) for nb in cron_notebooks() if nb.resolve() != eng.resolve())
    _json(h, 200, {"jobs": rows, "elsewhere": others})


TASK_MAX = 4000


def _wanted(body) -> tuple[dict, str]:
    """(schedule, task) from what was typed and chosen; ValueError says what is
    missing. A time chosen with the buttons counts; otherwise the words must say it."""
    from ..cronops import parse_schedule
    from ..when import check
    text = str(body.get("text", "")).strip()
    if not text:
        raise ValueError("Say what Aura should do.")
    if len(text) > TASK_MAX:
        raise ValueError(f"That is too long: {len(text)} characters, and a job can have {TASK_MAX}.")
    if body.get("schedule") is not None:
        return check(body["schedule"]), text
    schedule, task = parse_schedule(text)
    if not task:
        raise ValueError("Say what Aura should do too, not only when.")
    return schedule, task


def _too_many(eng) -> str:
    from ..cronops import load_jobs
    from ..tools.cron_tool import MAX_JOBS
    if sum(1 for j in load_jobs(eng) if j.get("status", "active") == "active") >= MAX_JOBS:
        return f"{MAX_JOBS} jobs are on already. Pause or remove one first."
    return ""


def _first(schedule: dict) -> str:
    import time
    from ..cronops import next_run_ts, when_words
    return when_words(next_run_ts({"schedule": schedule, "status": "active", "last_run_ts": None,
                                   "created_ts": time.time()}))


def _add(h, app, schedule: dict, task: str, before: str = "") -> None:
    from ..cronops import add_job, schedule_words
    shown = {"when": schedule_words(schedule), "first": _first(schedule)}
    if str(getattr(h, "headers", {}).get("X-Aura-Preview", "")) == "1":
        _json(h, 200, {"preview": True, "task": task, "schedule": schedule, **shown})
        return
    full = _too_many(_eng(app))
    if full:
        _json(h, 409, {"ok": False, "error": full})
        return
    job = add_job(_eng(app), task, schedule, before=before)
    _json(h, 200, {"ok": True, "id": job["id"], **shown})


def jobs_add(h, app, body) -> None:  # POST jobs {text: "every morning at 9: …"[, schedule]}
    try:
        schedule, task = _wanted(body)
    except ValueError as e:
        _json(h, 400, {"ok": False, "error": str(e), "ask_when": body.get("schedule") is None})
        return
    _add(h, app, schedule, task)


def _runner_op(h, op: str) -> None:
    from .. import setup_steps
    if op == "stop":
        from ..cronops import stop_watcher
        notes = setup_steps._bg_save({}, {"background.runner": "off"})
        stop_watcher()
        _json(h, 200, {"ok": True, "notes": notes})
        return
    if setup_steps.runner_kind() == "none":
        _json(h, 409, {"ok": False,
                       "error": "no per-user service manager — run `aura cron watch` in a terminal instead"})
        return
    _json(h, 200, {"ok": True, "notes": setup_steps._bg_save({}, {"background.runner": "on"})})


def jobs_op(h, app, job_id: str, body) -> None:  # POST jobs:id {op}
    from ..cronops import edit_job, get_job, remove_job, run_job, running_now, set_paused
    eng = _eng(app)
    op = str(body.get("op", ""))
    if job_id == "runner" and op in ("start", "stop"):
        _runner_op(h, op)
        return
    job = get_job(eng, job_id)
    if job is None:
        _json(h, 404, {"ok": False, "error": "That job isn't there any more."})
        return
    if op == "remove":
        remove_job(eng, job_id)
    elif op in ("pause", "resume"):
        full = _too_many(eng) if op == "resume" else ""
        if full:
            _json(h, 409, {"ok": False, "error": full})
            return
        set_paused(eng, job_id, op == "pause")
    elif op == "edit":
        try:
            schedule, task = _wanted({**body, "schedule": body.get("schedule")})
        except ValueError as e:
            _json(h, 400, {"ok": False, "error": str(e), "ask_when": body.get("schedule") is None})
            return
        edit_job(eng, job_id, task, schedule)
    elif op == "run":
        if running_now(job):
            _json(h, 409, {"ok": False, "error": "This job is running already."})
            return
        import threading
        t = threading.Thread(target=run_job, args=(eng, job_id), daemon=True, name=f"job:{job_id}")
        t.start()
        for _ in range(40):             # The page's next look must see it running
            t.join(0.05)
            if not t.is_alive() or running_now(get_job(eng, job_id) or {}):
                break
        _json(h, 200, {"ok": True, "started": True})
        return
    elif op in ("approve", "reject"):
        from ..approvals import answer, answer_path, find_pending
        # The answer is for the question that was on screen, no other
        want = str(body.get("approval") or "")
        if want != str((job.get("waiting") or {}).get("id") or "-") or find_pending(want, eng) is None:
            _json(h, 409, {"ok": False, "error": "That question isn't open any more."})
            return
        if not answer_path(eng, want).exists():
            answer(want, op == "approve", first=eng)
    else:
        _json(h, 400, {"ok": False, "error": "op must be pause, resume, run, edit, approve, reject or remove"})
        return
    _json(h, 200, {"ok": True})


def job_news(seen: dict) -> tuple[dict, list[dict]]:
    """What changed in any project's jobs since `seen`: runs that ended, and
    ones that began to wait for a yes. The scheduler is another program, so
    its file is what tells."""
    from ..cronops import cron_notebooks, load_jobs, running_now
    now, news = {}, []
    for nb in cron_notebooks():
        for j in load_jobs(nb):
            key = (str(nb), j.get("id"))
            asks = str((j.get("waiting") or {}).get("id") or "") if running_now(j) else ""
            now[key] = (int(j.get("runs") or 0), asks)
            was = seen.get(key)
            what = " ".join(str(j.get("task") or "").split())
            what = what if len(what) <= 80 else what[:79] + "…"
            if was is None:
                was = (0, "")               # Made and run between two looks
            if now[key][0] > was[0] and j.get("last_status"):
                ok = j["last_status"] == "ok"
                news.append({"kind": "run_ended", "level": "info" if ok else "warn",
                             "text": f"Scheduled job finished: {what}" if ok else
                             f"Scheduled job failed: {what} ({j.get('last_note') or 'no reason given'})"})
            if asks and asks != was[1]:
                news.append({"kind": "approval_needed", "level": "warn",
                             "text": f"A scheduled job needs your OK: {what}"})
    return now, news


def tell_job_news(runtimes, stop_event, every_s: float = 5.0) -> None:
    seen = None
    while not stop_event.is_set():
        try:
            now, news = job_news(seen or {})
            for n in news if seen is not None else []:
                runtimes.bus.publish(None, "notice", n)
            seen = now
        except Exception as e:                    # noqa: BLE001 - look again next time
            from ..eventlog import log_swallowed
            log_swallowed("app.job_news", e)
        stop_event.wait(every_s)


def blueprints_list(h, app, query) -> None:  # GET jobs/blueprints
    from ..blueprints import BLUEPRINTS
    _json(h, 200, {"blueprints": [{"name": k, **v} for k, v in BLUEPRINTS.items()]})


def blueprints_add(h, app, body) -> None:  # POST jobs/blueprints {name, values}
    from ..blueprints import fill, parse_values
    from ..cronops import parse_schedule
    name = str(body.get("name", ""))
    raw_values = body.get("values") or {}
    values = raw_values if isinstance(raw_values, dict) else parse_values(raw_values)
    try:
        task, when_text, _need = fill(name, values)
        schedule = parse_schedule(when_text)[0] if not isinstance(when_text, dict) else when_text
    except Exception as e:                    # noqa: BLE001 - unknown name/values
        _json(h, 400, {"ok": False, "error": str(e)})
        return
    if _need:
        _json(h, 400, {"ok": False, "error": "missing fields: " + ", ".join(_need)})
        return
    from ..blueprints import BLUEPRINTS
    _add(h, app, schedule, task, BLUEPRINTS[name].get("before", ""))


def runner_state(h, app, query) -> None:  # GET jobs/runner
    from ..cronops import watcher_alive
    from ..setup_steps import runner_kind
    beat = watcher_alive()
    kind = runner_kind()
    _json(h, 200, {"running": bool(beat), "kind": kind, "can_start": kind != "none",
                   "note": ("the scheduler is running" if beat else "not running — start it with: aura cron watch")})


# --- agents: dispatch + stop + collect (8.5) -------------------------------

def _scope_of(app):
    """The project's own rules (scope.json), as every chat loads them."""
    import json
    from ..mediator import Scope
    if getattr(app, "scope", None) is not None:
        return app.scope
    f = _eng(app) / "scope.json"
    return Scope.from_dict(json.loads(f.read_text(encoding="utf-8")) if f.exists() else {})


def helper_name(task: str) -> str:
    """Its first words, safe as a folder name: "Check the README" → check-the-readme."""
    import re
    words = re.findall(r"[a-z0-9]+", task.lower())[:4]
    return "-".join(words)[:32].strip("-") or "helper"


def agents_dispatch(h, app, body) -> None:  # POST agents/dispatch
    from ..background import spawn_background
    tasks = body.get("tasks") or []
    if not isinstance(tasks, list) or not tasks:
        _json(h, 400, {"ok": False, "error": "no tasks given"})
        return
    prepared = []
    for item in tasks:
        task = str(item.get("task", "") if isinstance(item, dict) else item).strip()
        if len(task) > TASK_MAX:
            _json(h, 400, {"ok": False, "error": f"That job is too long: {len(task)} characters, "
                                                 f"and a helper's job can have {TASK_MAX}."})
            return
        if task:
            prepared.append({"task": task, "name": (
                (str(item.get("name") or "")[:40] if isinstance(item, dict) else "") or helper_name(task))})
    if not prepared:
        _json(h, 400, {"ok": False, "error": "no tasks given"})
        return
    if body.get("preview") or body.get("confirm") is False:
        _json(h, 200, {"ok": False, "preview": True, "tasks": prepared})
        return
    from ..paths import workspace_for
    # a REAL profile object — the name string would crash the child lazily
    # ('str' has no context_length) at its first model call
    profile_obj = None
    for rt in (app.runtimes.by_id or {}).values():
        profile_obj = getattr(rt, "profile", None)
        break
    if profile_obj is None:
        from ..cli import build_agent
        profile_obj = build_agent(_eng(app), getattr(app, "profile", None))[0]
    root = workspace_for(_eng(app))
    rows = []
    for item in prepared:
        task = item["task"]
        handle = spawn_background(_eng(app), profile_obj, _scope_of(app),
                                  _eng(app) / "audit.jsonl", task,
                                  name=item["name"])
        rows.append({"id": handle["handle"], "name": handle["name"], "task": task})
    _json(h, 200, {"ok": True, "dispatched": rows})
