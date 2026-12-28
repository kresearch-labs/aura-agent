"""cron_tool.py — the model schedules work.

Aura: the same store as `aura cron` (cronops.py); creating or resuming a job
ASKS the user first (graded G3); at most MAX_JOBS active; a schedule Aura can't
read is refused (the old parser quietly made it hourly); scheduled runs can't
schedule (cron runs drop execute tools — surfaces.gate_mediator). Results: the
run's log, plus any gateway channel the user set up.
"""
from __future__ import annotations

import time
from pathlib import Path

from ..mediator import BlastRadius, Mediator, ToolSpec

CRONJOB = "cronjob"
MAX_JOBS = 20


def schedule_of(text: str) -> tuple[dict | None, str]:
    """(schedule, the task text left) — None when the schedule isn't clear."""
    from ..when import read
    return read(text)


def _show(j: dict) -> str:
    s = j.get("schedule", {})
    from ..cronops import schedule_words
    when = schedule_words(s)
    last = j.get("last_status") or "not run yet"
    return f"{j['id']}  [{j.get('status', 'active')}]  {when}  — {j['task'][:80]}  ({last})"


def register(mediator: Mediator, dispatch: dict, eng: Path) -> None:
    from .. import cronops as C

    def cronjob(args) -> str:
        action = str(args.get("action") or "list").lower()
        jobs = C.load_jobs(eng)
        if action == "list":
            return "\n".join(_show(j) for j in jobs) or "no scheduled jobs in this project"
        if action == "create":
            task = str(args.get("task") or "").strip()
            sched, _rest = schedule_of(str(args.get("schedule") or ""))
            if not task:
                return "error: give the task to run"
            if sched is None:
                return ("error: schedule not understood — use 'every 2 hours', 'every day at 09:30', "
                        "'every monday at 09:00', 'every weekday at 18:00', 'tomorrow at 15:00' "
                        "(once) or 'in 30 minutes' (once)")
            if sum(1 for j in jobs if j.get("status", "active") == "active") >= MAX_JOBS:
                return f"error: {MAX_JOBS} jobs are active already — remove or pause one first"
            j = C.add_job(eng, task, sched)
            return ("scheduled: " + _show(j) + "\nIt runs while `aura cron watch` is "
                    "running (start it once; the system's scheduler can keep it on).")
        jid = str(args.get("id") or "")
        if not any(j.get("id") == jid for j in jobs):
            return f"error: no job {jid!r} — action list shows them"
        if action == "remove":
            C.remove_job(eng, jid)
            return f"removed {jid}"
        if action in ("pause", "resume"):
            C.set_paused(eng, jid, action == "pause")
            return f"{jid} {'paused' if action == 'pause' else 'active again'}"
        return "error: action is create, list, pause, resume or remove"

    mediator.register(ToolSpec(CRONJOB, BlastRadius.EXECUTE, lambda a: None))
    dispatch[CRONJOB] = cronjob
