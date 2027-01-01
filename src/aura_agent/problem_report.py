"""problem_report.py — a file to share when something goes wrong.

What Aura is, what the doctor says, which tasks didn't finish and where Aura
itself broke. Never: messages, tasks, answers, keys, addresses, folder or chat
names. The person reads it before sharing; Aura sends it nowhere.
"""
from __future__ import annotations

import json
import time
import traceback
from pathlib import Path

KEEP = 50


def _errors_file() -> Path:
    from .paths import aura_home
    return aura_home() / "logs" / "errors.jsonl"


def note_error(exc: BaseException, where: str = "") -> None:
    """Remember where Aura broke: the kind of error and Aura's own lines, not
    the message (it can quote a chat). Never raises."""
    try:
        root = Path(__file__).resolve().parent
        steps = []
        for fr in traceback.extract_tb(exc.__traceback__):
            try:
                name = Path(fr.filename).resolve().relative_to(root).as_posix()
            except (ValueError, OSError):
                continue
            steps.append(f"{name}:{fr.lineno} {fr.name}")
        row = {"ts": int(time.time()), "kind": type(exc).__name__, "where": where, "at": steps[-3:]}
        if getattr(exc, "why", ""):        # A code or a kind of error, never the message
            row["why"] = str(exc.why)[:60]
        f = _errors_file()
        lines = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
        from .save_file import write_text
        write_text(f, "\n".join([*lines[-(KEEP - 1):], json.dumps(row)]) + "\n")
    except Exception:                      # noqa: BLE001 - a report must not break the work
        pass


def _when(ts) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(ts)))
    except (TypeError, ValueError, OSError, OverflowError):
        return "?"


def _rows(f: Path) -> list[dict]:
    out = []
    try:
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                out.append(row)
    except (OSError, UnicodeDecodeError):
        pass
    return out


def build(eng, checks: list[dict] | None = None) -> str:
    import platform
    from . import __version__
    from .feedback import _scrub, system_name
    out = ["# Aura problem report", "",
           "No messages, tasks, keys, addresses or folder names are in here. "
           "Read it before you share it.", "",
           "## Aura", f"- Version: {__version__}",
           f"- System: {system_name()} {platform.release()} ({platform.machine()}), "
           f"Python {platform.python_version()}"]
    try:
        from .config import resolve
        p = resolve(None)
        local = any(h in p.base_url for h in ("//localhost", "//127.0.0.1", "//[::1]"))
        out.append(f"- Model: {_scrub(p.model) or 'none chosen'} "
                   f"({'reached at an address on this computer' if local else 'reached online'})")
    except Exception:                      # noqa: BLE001 - no model yet is part of the report
        out.append("- Model: none connected")
    if checks is None:
        from .doctor_checks import run_checks
        checks, _ = run_checks()
    out += ["", "## Doctor"]
    for c in checks:
        # a connection's own name can say who someone works for
        name = "a connection's address" if c["name"].startswith("endpoint") else c["name"]
        mark = "problem" if not c.get("ok") else "note" if c.get("note") else "ok"
        said = "" if mark == "ok" or name != c["name"] \
            or c["name"] in ("active profile", "config home writable") \
            else f" — {_scrub(str(c.get('detail') or ''))[:200]}"
        out.append(f"- {name}: {mark}{said}")
    out += ["", "## Where Aura broke (newest first)"]
    broke = _rows(_errors_file())[::-1][:15]
    out += [f"- {_when(r.get('ts'))} · {r.get('kind')}{' · ' + r['where'] if r.get('where') else ''}"
            f"{' · ' + ' > '.join(r.get('at') or []) if r.get('at') else ''}" for r in broke] or ["- nothing recorded"]
    out += ["", "## Tasks that didn't finish, last 20 (newest first)"]
    bad = []
    try:
        for f in sorted((Path(eng) / "receipts").glob("run-*.json"), reverse=True)[:20]:
            try:
                r = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if r.get("status") != "completed":
                bad.append(f"- {_when(r.get('started_ts'))} · {r.get('status')} · {r.get('steps', 0)} steps · "
                           f"{r.get('tool_errors', 0)} of {r.get('tool_calls', 0)} actions failed")
    except OSError:
        pass
    out += bad or ["- none"]
    out += ["", "## Actions that failed, last 200 (newest first)"]
    failed = []
    for r in _rows(Path(eng) / "audit.jsonl")[-200:][::-1]:
        status = str(r.get("status", ""))
        if status.startswith("TOOL_ERROR"):
            call = str(r.get("call") or "?")
            call = "a connected app" if call.startswith("mcp__") else call
            failed.append(f"- {_when(r.get('ts'))} · {call} · {(status.split(':') + ['?'])[1]}")
    out += failed[:20] or ["- none"]
    return "\n".join(out) + "\n"


def save(text: str) -> Path:
    from .paths import aura_home
    from .save_file import write_text
    dest = aura_home() / "feedback-bundles" / f"aura-problem-report-{time.strftime('%Y%m%d-%H%M%S')}.md"
    write_text(dest, text)
    return dest
