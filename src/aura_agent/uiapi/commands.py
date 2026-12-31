"""Command and shell routes with captured output (plan 3.5)."""

from __future__ import annotations

import json

from .errors import Refused


def _json(h, code: int, payload: dict) -> None:
    h.answer(code, json.dumps(payload, default=str).encode(),
             "application/json; charset=utf-8")


def command(h, app, chat_id: str, body) -> None:
    rt = app.runtimes.get(chat_id)
    if rt is None:
        raise Refused(f"no such chat: {chat_id}")
    out = rt.run_command(str(body["line"]))
    payload = {"lines": out.get("lines") or [], "task": out.get("task")}
    if out.get("queued"):
        payload["queued"] = True
        payload["as"] = out.get("as")
        payload["exit"] = bool(out.get("exit"))
    elif out.get("exit"):
        payload["exit"] = True                      # The caller's quit surface
    if out.get("action"):
        payload["action"] = out["action"]           # B.24 face actions: the app too
    if out.get("switch_chat_id"):
        payload["switch_chat_id"] = out["switch_chat_id"]
    if out.get("authorization_pending"):
        payload["authorization_pending"] = True
    _json(h, 200, payload)


def shell(h, app, chat_id: str, body) -> None:
    rt = app.runtimes.get(chat_id)
    if rt is None:
        raise Refused(f"no such chat: {chat_id}")
    if rt.running:
        raise Refused("a task is running — stop it first")
    rt.run_shell(str(body["cmd"]))
    h.answer(202, b'{"ok": true}', "application/json; charset=utf-8")


NOT_HERE = {"/app"}                                    # The desktop is already open


def complete(h, app, query) -> None:
    """GET complete/commands?q=<the line so far>: the terminal's own menu."""
    from ..tui.complete import arg_items, command_items
    first, gap, rest = str(query.get("q", "") or "").partition(" ")
    if not gap:
        items = [i for i in command_items(first, app.runtimes.eng) if i.label not in NOT_HERE]
    else:
        items = [] if " " in rest else arg_items(first.lower(), rest)
    _json(h, 200, {"items": [{"insert": i.insert, "label": i.label, "note": i.hint,
                              "kind": i.kind} for i in items]})
