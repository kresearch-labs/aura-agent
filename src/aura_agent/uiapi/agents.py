"""Background-agent routes for the panel's Helpers section (B.10.4).

Read-only + steer. Dispatch/Collect/Stop belong to 8.5's Agents view and stay
there — the panel only mirrors what the runtime already runs.
"""

from __future__ import annotations

import json


def _json(h, code: int, payload: dict) -> None:
    h.answer(code, json.dumps(payload, default=str).encode("utf-8"),
             "application/json; charset=utf-8")


def agents_list(h, app, query) -> None:  # GET agents
    from .. import background
    rows = []
    for hd in background.list_handles():
        started = hd.get("started_ts")
        rows.append({
            "id": hd.get("handle"),
            "name": hd.get("name"),
            "task": hd.get("task"),
            "status": hd.get("status"),
            "started": started,
            "finished": hd.get("finished_ts"),
            "error": hd.get("error") or "",
            "steps": hd.get("steps"),
            "summary": hd.get("summary"),
        })
    _json(h, 200, {"list": rows})


def agents_steer(h, app, agent_id: str, body) -> None:  # POST agents:id/steer
    from .. import background
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        _json(h, 400, {"ok": False, "queued": False, "error": "no guidance given"})
        return
    ok = background.steer(agent_id, text)
    if not ok:
        known = next((hd for hd in background.list_handles()
                      if hd.get("handle") == agent_id), None)
        if known is not None:
            _json(h, 409, {
                "ok": False,
                "queued": False,
                "agent_id": agent_id,
                "status": known["status"] if known.get("status") not in (None, "running") else "finished",
                "error": "it has finished already",
            })
            return
        _json(h, 404, {"ok": False, "error": "no such agent (or it already finished)"})
        return
    _json(h, 200, {"ok": True, "queued": True, "agent_id": agent_id,
                   "note": "Told. It reads this before its next step."})


def agents_clear(h, app) -> None:  # POST agents/clear
    from .. import background
    _json(h, 200, {"ok": True, "cleared": background.clear_finished()})


def agents_stop(h, app, agent_id: str, body) -> None:  # POST agents:id/stop
    from .. import background
    ok = background.stop(agent_id)
    if not ok:
        # same contract as steer: finished children are not an error;
        # unknown ids are
        known = any(hd.get("handle") == agent_id for hd in background.list_handles())
        if known:
            _json(h, 200, {"ok": True, "note": "already finished — collect its result"})
            return
        _json(h, 404, {"ok": False, "error": "no such agent (or it already finished)"})
        return
    _json(h, 200, {"ok": True, "note": "stop requested — the child winds down "
                                       "at its next step"})


def agents_collect(h, app, agent_id: str, body) -> None:  # POST agents:id/collect
    from pathlib import Path as _P
    from .. import background
    hd = background.collect(agent_id)
    if hd is None:
        _json(h, 404, {"ok": False, "error": "no such agent (or it is still running)"})
        return
    # The child ran in its own session file: its id opens in the chats view
    from ..session_store import written_id
    file = _P(hd["session"]) if hd.get("session") else None
    if file is None and hd.get("root"):
        # died before its first step: the child root's own sessions
        # folder (if any) still names the chat
        try:
            file = max((_P(hd["root"]) / "sessions").glob("*.jsonl"),
                       key=lambda f: f.stat().st_mtime, default=None)
        except OSError:
            pass
    chat_id = (written_id(file) or file.stem) if file is not None else ""
    _json(h, 200, {"ok": True,
                   "name": hd.get("name", ""),
                   "status": hd.get("status", ""),
                   "summary": hd.get("summary") or "",
                   "error": hd.get("error") or "",
                   "steps": hd.get("steps"),
                   "chat_id": chat_id})
