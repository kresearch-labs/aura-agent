"""Persona routes — the app's structured surface for the /persona collection.

Same engine as the CLI (pblocks.py), so the app and the terminal can never
disagree. The personal pblock is always on, never switchable, discardable or
deletable here either. Train stays on the existing generic command endpoint
(POST /api/v1/chats/:id/command with "/persona train [...]") — it starts a
runtime task, not a request/response action.
"""
from __future__ import annotations

import json

from .. import pblocks as P, windows_part
from .errors import Refused


def _json(h, code: int, payload: dict) -> None:
    h.answer(code, json.dumps(payload, default=str).encode(),
             "application/json; charset=utf-8")


def _chat_key(app, chat_id: str) -> str:
    """The panel's per-chat key is the session file's stem, not the URL id."""
    if not chat_id:
        return ""
    from .chats import _session_of                     # Open in the engine or only on disk
    session = _session_of(app, chat_id)
    if session is None:
        raise Refused(f"no such chat: {chat_id}")
    return session.path.stem


def _known(name: str) -> str:
    if name not in P.all_pblocks():
        raise Refused(f"no pblock named '{name}'")
    return name


def _state(app, chat_id: str) -> dict:
    chat = _chat_key(app, chat_id)
    chosen = P.chosen(chat) if chat else {}
    blocks = []
    for name in P.all_pblocks():
        personal = name == P.PERSONAL
        blocks.append({
            "name": name,
            "purpose": P.purpose(name),
            "personal": personal,
            # personal is always on (variants/personal.md); every other block
            # shows on/off only once it is part of this chat's panel.
            "in_chat": personal or name in chosen,
            "on": True if personal else bool(chosen.get(name)),
        })
    return {
        "enabled": P.enabled(),
        "chat": chat_id or "",
        "personal": P.PERSONAL,
        "packages_missing": P.missing_packages(),
        "windows_part": windows_part.missing(),
        "matching_fault": bool(P.matching_fault()),
        "folder": str(P.stores_dir()),
        "blocks": blocks,
    }


def state(h, app, query) -> None:                       # GET persona
    _json(h, 200, _state(app, query.get("chat", "")))


def set_enabled(h, app, body) -> None:                  # POST persona/enabled
    from .. import options
    on = bool(body["on"])
    options.set_("pblocks.on", on, who="user")
    _json(h, 200, {"ok": True, "on": on})


def switch(h, app, body) -> None:                       # POST persona/switch
    name = _known(str(body["name"]))
    if name == P.PERSONAL:
        raise Refused("the personal pblock is always on — it learns how you "
                      "like to work")
    chat = _chat_key(app, str(body["chat"]))
    on = bool(body["on"])
    P.switch(chat, name, on)
    _json(h, 200, {"ok": True, "name": name, "on": on, "chat": str(body["chat"])})


def discard(h, app, body) -> None:                      # POST persona/discard
    name = _known(str(body["name"]))
    if name == P.PERSONAL:
        raise Refused("the personal pblock can't leave a chat — its files stay "
                      "and it keeps learning how you like to work")
    chat = _chat_key(app, str(body["chat"]))
    P.discard(chat, name)
    _json(h, 200, {"ok": True, "name": name, "chat": str(body["chat"])})


def delete(h, app, body) -> None:                       # POST persona/delete
    name = _known(str(body["name"]))
    if name == P.PERSONAL:
        raise Refused("the personal pblock is always on and can't be deleted")
    if body.get("confirm") != "yes":
        raise Refused(f"deleting {name} removes its files for every chat and "
                      "can't be undone — confirm it first")
    chat_id = str(body.get("chat") or "")
    chat = _chat_key(app, chat_id) if chat_id else ""
    gone = P.delete(name)
    if chat:
        P.discard(chat, name)
    _json(h, 200, {"ok": True, "name": name, "removed": gone})


def add(h, app, body) -> None:                          # POST persona/add
    """Bring a pblock in from `path`, or from what the person picks in the
    computer's own window (`pick`: "folder" or "file"). One that is already
    here is only replaced after a yes (`replace`)."""
    path = str(body.get("path") or "").strip()
    if not path:
        from ..paths import profile_name
        from ..uiserver import switch
        kind = "file" if body.get("pick") == "file" else "folder"
        answer = switch.run(["pick-pblock", kind], profile=profile_name(), timeout=None)
        if answer.get("error"):
            raise Refused(f"the {kind} window can't open on this computer")
        path = str(answer.get("path") or "")
        if not path:
            _json(h, 200, {"ok": False, "cancelled": True})
            return
    try:
        names = P.add(path, replace=bool(body.get("replace")))
    except P.AlreadyHere as e:
        _json(h, 200, {"ok": False, "here": e.names, "path": path})
        return
    except (OSError, ValueError) as e:
        raise Refused(f"couldn't add it: {e}")
    if not names:
        raise Refused("there is no pblock in it")
    _json(h, 200, {"ok": True, "added": names})


_ROWS: dict = {"key": None, "rows": []}                 # The last pblock looked at: reading 115k takes seconds


def _rows(name: str) -> list[dict]:
    """Every lesson, what it learned and was taught first (newest on top)."""
    d = P.stores_dir()
    seen = []
    for part in ("_store.jsonl", "_meta.jsonl", "_embeddings.npy"):
        try:
            st = (d / f"{name}{part}").stat()
            seen.append((st.st_mtime_ns, st.st_size, st.st_ino))
        except OSError:
            seen.append(None)
    key = (str(d), name, tuple(seen))
    if _ROWS["key"] != key:
        rows = P.lessons(name)
        own = sorted((r for r in rows if r["kind"] != "trained"),
                     key=lambda r: r["at"], reverse=True)
        _ROWS.update(key=key, rows=own + [r for r in rows if r["kind"] == "trained"])
    return _ROWS["rows"]


def lessons(h, app, query) -> None:                     # GET persona/lessons
    """?learned=1: the newest it learned. Else all of them, a part at a time:
    ?q= words, &retired=1 with the retired ones, &from= &n= which part."""
    name = _known(query.get("name") or P.PERSONAL)
    learned_only = query.get("learned") == "1"
    max_rows = 5000
    n = 10
    if not learned_only:
        n = max_rows
    try:
        n = int(query.get("n") or n)
        start = max(0, int(query.get("from") or 0))
    except (TypeError, ValueError) as e:
        raise Refused("n must be a positive integer no greater than 5000") from e
    if not 1 <= n <= max_rows:
        raise Refused("n must be a positive integer no greater than 5000")
    missing = P.missing_packages()
    if missing:
        _json(h, 200, {"name": name, "rows": [], "missing": missing,
                       "note": "needs " + ", ".join(missing)
                               + " (part of Aura's install — reinstall Aura to add them)"})
        return
    rows = _rows(name)
    if learned_only:
        rows = [r for r in rows if r["kind"] != "trained"]
    if learned_only or query.get("retired") == "0":
        rows = [r for r in rows if r["status"] == "active"]
    words = str(query.get("q") or "").lower().split()
    if words:
        rows = [r for r in rows if all(w in (r["text"] + " " + r["task"]).lower() for w in words)]
    _json(h, 200, {"name": name, "rows": rows[start:start + n], "total": len(rows),
                   "missing": []})


def apply(h, app, body) -> None:                        # POST persona/apply
    _known(str(body["pblock"]))
    missing = P.missing_packages()
    if missing:
        raise Refused("review and apply need " + ", ".join(missing)
                      + " (part of Aura's install — reinstall Aura to add them)")
    try:
        out = P.apply_review({"pblock": str(body["pblock"]),
                              "lessons": list(body.get("lessons") or []),
                              "note": str(body.get("note") or "")})
    except (OSError, ValueError) as e:
        raise Refused(f"couldn't apply it: {e}")
    _json(h, 200, {"ok": True, **out})


def forget(h, app, body) -> None:                       # POST persona/forget
    case_id = str(body["id"])
    name = str(body.get("pblock") or "")
    if name:
        _known(name)
    _json(h, 200, {"ok": P.forget_habit(case_id, name), "id": case_id})


def change(h, app, body) -> None:                       # POST persona/change
    try:
        ok = P.change_habit(str(body["id"]), str(body["words"]))
    except ValueError as e:
        raise Refused(str(e))
    if not ok:
        raise Refused("that habit isn't there any more")
    _json(h, 200, {"ok": True, "id": str(body["id"])})
