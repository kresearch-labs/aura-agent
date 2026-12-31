"""audit_chain.py — the chain view. `aura audit` / chat audit renders the
audit.jsonl event chain as a narrative investigation timeline (action → reason
→ artifact → proof), SAME vocabulary the run view used (one event schema,
versioned — the investigation interface).

Pre-graded-autonomy question ANSWERED (open item): audit.jsonl already records
ts/call/args_hash/target/status — a fixed, versioned event schema. Sufficient
for the chain view; graded autonomy (G0-G3) will EXTEND the schema additively,
never break it.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path


_LOCK_WAIT = 2.0


def _lock(stream) -> bool:
    """Take the same audit-file lock as sessions.locked_append."""
    started = time.monotonic()
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if time.monotonic() - started >= _LOCK_WAIT:
                return False
            time.sleep(0.02)


def _unlock(stream) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def append_record(path: Path, record: dict) -> None:
    """Append one mediator record, sealing it to the preceding sealed record.

    Reading the predecessor and writing happen under the shared audit-file lock,
    so concurrent project writers cannot silently fork the new verifiable suffix.
    A writer that cannot get the lock retains the old unsealed-record behavior;
    verification then says that link is unavailable instead of inventing a pass.
    """
    from .receipts import _digest_obj

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        locked = _lock(stream)
        line_record = dict(record)
        if locked:
            stream.seek(0)
            previous_sha = None
            for raw in reversed(stream.read().decode("utf-8", errors="replace").splitlines()):
                if not raw.strip():
                    continue
                try:
                    previous = json.loads(raw)
                except json.JSONDecodeError:
                    break
                if isinstance(previous, dict):
                    previous_sha = previous.get("self_sha")
                break
            line_record.pop("self_sha", None)
            line_record.pop("prev_sha", None)
            if previous_sha:
                line_record["prev_sha"] = previous_sha
            line_record["self_sha"] = _digest_obj(line_record)
        stream.seek(0, os.SEEK_END)
        stream.write((json.dumps(line_record, ensure_ascii=False) + "\n").encode("utf-8"))
        stream.flush()
        if locked:
            _unlock(stream)


def verify_chain(eng: Path) -> dict:
    """Verify the audit log's sealed suffix without blessing legacy JSONL rows.

    Old audit records carry no content/link fingerprints. They remain visible in
    the timeline and are counted as legacy, but cannot produce an intact verdict.
    Malformed records are verification failures rather than being skipped like
    the narrative-only loader.
    """
    from .receipts import _digest_obj

    path = Path(eng) / "audit.jsonl"
    breaks: list[dict] = []
    total = checked = legacy = 0
    previous_sha = None
    try:
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    except OSError:
        lines = []
        breaks.append({"line": 0, "reason": "unreadable"})
    for number, raw in enumerate(lines, 1):
        if not raw.strip():
            continue
        try:
            record = json.loads(raw)
            if not isinstance(record, dict):
                raise ValueError("record is not an object")
        except (json.JSONDecodeError, ValueError):
            breaks.append({"line": number, "reason": "unreadable"})
            previous_sha = None
            continue
        total += 1
        own = record.get("self_sha")
        if not isinstance(own, str) or not own:
            legacy += 1
            previous_sha = None
            continue
        checked += 1
        unsigned = dict(record)
        unsigned.pop("self_sha", None)
        if own != _digest_obj(unsigned):
            breaks.append({"line": number, "reason": "content changed"})
        linked = record.get("prev_sha")
        if previous_sha is not None and linked != previous_sha:
            breaks.append({"line": number, "reason": "chain break",
                           "expected_prev": previous_sha})
        elif previous_sha is None and linked:
            breaks.append({"line": number, "reason": "chain break",
                           "expected_prev": "no sealed predecessor"})
        previous_sha = own
    available = bool(checked or breaks)
    note = "no audit actions recorded"
    if breaks:
        note = "audit chain verification found unreadable, changed or unlinked records"
    elif not checked and legacy:
        note = "audit integrity unavailable: legacy records have no tamper-evident links"
    elif checked and legacy:
        note = f"sealed audit links verified; {legacy} legacy record(s) remain unavailable"
    elif checked:
        note = "tamper-evident audit links verified"
    return {"ok": available and not breaks, "available": available,
            "checked": checked, "total": total, "legacy": legacy,
            "breaks": breaks, "note": note}


def _load(eng) -> list[dict]:
    p = Path(eng) / "audit.jsonl"
    if not p.exists():
        return []
    out = []
    for ln in p.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(ln)
        except json.JSONDecodeError:
            continue
        out.append(r)
    return out


def _fmt_ts(ts) -> str:
    try:
        return time.strftime("%H:%M:%S", time.localtime(float(ts)))
    except (TypeError, ValueError):
        return "??:??"


def is_note(status: str) -> bool:
    """A line about an action (you allowed it, a hook said something) — the
    action itself has its own line, so this one never counts as another."""
    return (status.startswith("OK_") and not status.startswith("OK_SLOW")) \
        or status.startswith("HOOK_NOTE")


_ALLOWED = {"OK_APPROVED": "you allowed it", "OK_SCOPE": "you allowed it", "OK_OUTSIDE": "you allowed it",
            "OK_GRANT": "allowed earlier", "OK_BOX": "ran in the safe box"}
_STOPPED = {"REFUSED_OPERATOR": "you didn't allow it", "REFUSED_MODE": "not allowed while planning",
            "REFUSED_SCOPE": "this address isn't allowed", "REFUSED_HOOK": "one of your hooks stopped it",
            "REFUSED_OUTSIDE": "outside the project folder", "REFUSED_ASSIST": "it needed your yes",
            "REFUSED_PACK": "not part of this kind of task", "REFUSED_PATH": "this file is protected"}


def history(rows: list[dict], limit: int = 60) -> list[dict]:
    """The actions in plain words, newest first: {ts, call, target, state, why}.
    state: done | stopped | failed."""
    out: list[dict] = []
    allowed: dict[str, str] = {}
    for r in rows:
        status, call = str(r.get("status", "")), str(r.get("call") or "?")
        head = status.split(":", 1)[0]
        if is_note(status):
            if head == "HOOK_NOTE" and out:
                out[-1]["why"] = " ".join(("hook: " + status.partition(":")[2]).split())[:160]
            elif head in _ALLOWED:
                allowed[call] = _ALLOWED[head]
            continue
        state = "done" if status.startswith("OK") else "stopped" if head.startswith("REFUSED") else "failed"
        why = (allowed.pop(call, "") if state == "done" else _STOPPED.get(head, "stopped") if state == "stopped"
               else (status.split(":") + [""])[1])
        out.append({"ts": r.get("ts"), "call": call, "target": str(r.get("target") or "")[:200],
                    "state": state, "why": why})
    return out[::-1][:limit]


def chain_summary(rows: list[dict]) -> list[dict]:
    """Per-target rollup: {target, ok, blocked, tools}."""
    rollup: dict[str, dict] = {}
    for r in rows:
        t = r.get("target") or "(none)"
        e = rollup.setdefault(t, {"target": t, "ok": 0, "blocked": 0,
                                  "tools": set()})
        if is_note(str(r.get("status", ""))):
            pass
        elif str(r.get("status", "")).startswith("OK"):
            e["ok"] += 1
        elif str(r.get("status", "")).startswith("REFUSED"):
            e["blocked"] = e.get("blocked", 0) + 1
        if r.get("call"):
            e["tools"] = e.get("tools", set()) | {r["call"]}
    for e in rollup.values():
        e["tools"] = sorted(e["tools"])
    return list(rollup.values())


def chain_view(eng, limit: int = 40) -> str:
    """Narrative timeline — what it did, to what, what survived."""
    rows = _load(eng)
    if not rows:
        return "no actions recorded yet — the audit chain fills as the agent works"
    acts = [r for r in rows if not is_note(str(r.get("status", "")))]
    ok_n = sum(1 for r in acts if str(r.get("status", "")).startswith("OK"))
    blocked_n = sum(1 for r in rows
                    if str(r.get("status", "")).startswith("REFUSED"))
    head = f"audit chain: {len(acts)} actions · {ok_n} ok · {blocked_n} blocked"
    lines = [head]
    for r in rows[-limit:]:
        ts = _fmt_ts(r.get("ts"))
        call = r.get("call", "?")
        target = r.get("target") or "-"
        status = str(r.get("status", ""))
        if status == "OK":
            lines.append(f"  ✔ {ts}  {call:14s} {target}")
        elif status.startswith("REFUSED_SCOPE"):
            lines.append(f"  ✘ {ts}  {call:14s} {target} — outside what "
                         "I'm allowed to touch")
        elif status.startswith("REFUSED"):
            reason = status.split(":", 1)[-1] if ":" in status else status
            extra = f" — {reason[:48]}" if reason else ""
            lines.append(f"  ✘ {ts}  {call:14s} {target} — blocked{extra}")
        else:
            lines.append(f"  · {ts}  {call:14s} {target} — {' '.join(status.split())[:40]}")
    if len(rows) > limit:
        lines.append(f"  … +{len(rows) - limit} earlier lines")
    lines.append("full detail: the notebook's audit.jsonl (fixed schema, "
                 "args hashed — secrets never stored)")
    return "\n".join(lines)
