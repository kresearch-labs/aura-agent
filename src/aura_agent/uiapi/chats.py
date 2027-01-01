"""Chat routes: list, read, messages, lifecycle, settings.

Every reply carries X-Aura-API: 1 (added by the server's send_response). A
chat that exists only in memory (lazy, never messaged) has no file on disk —
routes read it through its ChatRuntime.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
import re
import threading

from .. import tool_names
from ..open_file import is_doc, open_file
from .errors import Refused

def _json(h, code: int, payload: dict) -> None:
    h.answer(code, json.dumps(payload, default=str).encode(),
             "application/json; charset=utf-8")


def refuse(h, reason: str) -> None:
    """422 with the engine's own reason (Part C error table)."""
    raise Refused(reason)


def _runtime_or_404(app, chat_id: str):
    rt = app.runtimes.get(chat_id) if app.runtimes is not None else None
    if rt is not None:
        return rt
    # not open right now: resolve from disk into an open runtime
    from .. import session_store
    path, _ = session_store.resolve(Path(app.runtimes.eng), chat_id, everywhere=False)
    if path is None:
        return None
    return app.runtimes.open(chat_id)   # Resolve by id: resolve normalises


# ------------------------------------------------------------------ list ---
def chats_list(h, app, query) -> None:
    from .. import session_store as SS
    q = str(query.get("q", "") or "")
    include_trash = str(query.get("trash", "0")) in ("1", "true")
    include_archived = str(query.get("archived", "0")) in ("1", "true")
    eng = Path(app.runtimes.eng)
    from ..history import project_name
    project = project_name(eng)
    every_disk = SS.list_sessions(eng)          # For the on-disk set, warts and all
    def matching(rows, root):
        if not q:
            return rows
        return [{**s, "found": snip} for s, snip in SS.find_chats(
            rows, q, lambda s: Path(s.get("path") or SS.chat_path(s, root)
                                    or root / "sessions" / s["file"]))]
    items = matching(every_disk, eng)
    others: dict[str, str] = {}                 # Root → project id, all=1 only
    if str(query.get("all", "0")) in ("1", "true"):
        from .projects import project_rows
        others = {r["root"]: r["id"] for r in project_rows(app) if not r["here"]}
        for root in others:
            more = matching(SS.list_sessions(Path(root)), Path(root))
            items = items + [{**s, "root": root} for s in more]
    if not include_archived:
        items = [s for s in items if not s.get("archived")]
    if include_trash:
        # the view's Trash group filters on deleted: mark the trashed rows
        items = [{**s, "deleted": True} for s in matching(SS.trashed(eng), eng)] + \
            [{**s, "deleted": True, "root": root}
             for root in others for s in matching(SS.trashed(Path(root)), Path(root))] + list(items)
    on_disk = {s.get("id") for s in every_disk}
    now = __import__("time").time()
    for chat_id, rt in (app.runtimes.by_id.items() if app.runtimes else []):
        if chat_id in on_disk or chat_id is None:
            continue
        sess = rt.session
        flags = getattr(sess, "flags", {}) or {}
        if q and q.lower() not in (getattr(sess, "title", "") or "").lower() \
                and q.lower() not in chat_id.lower():
            continue
        if flags.get("archived") and not include_archived:
            continue
        items.append({"id": chat_id,
                      "title": getattr(sess, "title", "") or "",
                      "project": project,
                      "files": [],
                      "pinned": bool(flags.get("pinned")),
                      "archived": bool(flags.get("archived")),
                      "last_ts": now})
    out = []
    if include_trash:
        # the sidebar's trash rows count down to auto-purge:
        # deleted_ts + chats.trash_days, in whole days
        from ..options import get as _oget
        try:
            trash_days = float(_oget("chats.trash_days"))
        except Exception:                     # noqa: BLE001
            trash_days = 30.0
    else:
        trash_days = 30.0
    import math
    from ..runtime import chat_marks
    marks = {root: chat_marks.read(root) for root in ("", *others)}
    marks[""] = chat_marks.read(eng)
    leaving = getattr(app.runtimes, "leaving", ())
    now_ts = __import__("time").time()
    for s in items:
        if s.get("id") in leaving and not s.get("root"):
            if s.get("deleted") or not include_trash:
                continue
            s = {**s, "deleted": True, "deleted_ts": now_ts}    # Ending its last step
        away = others.get(s.get("root") or "")
        row_deleted_ts = s.get("deleted_ts") or 0
        row = {
            "id": s.get("id", ""),
            "title": s.get("title", "") or s.get("preview", "")[:60],
            "project": project_name(Path(s.get("root") or eng)),
            "files": list(s.get("files") or []),
            "outcome": None if away else _outcome_of(app, s.get("id") or ""),
            "model": "" if away else _model_of(app, s.get("id") or ""),
            "pinned": bool(s.get("pinned")),
            "archived": bool(s.get("archived")),
            "deleted": bool(s.get("deleted")),
            "updated": s.get("last_ts") or s.get("used_ts") or 0,
            "deleted_ts": row_deleted_ts,
        }
        if not row["deleted"]:
            row.update({m: True for m in marks.get(s.get("root") or "", {}).get(row["id"], ())})
        if s.get("found"):
            row["found"] = s["found"]
        if away:
            row["project_id"] = away             # Opens in its own project
        if row["deleted"] and row_deleted_ts:
            row["days_left"] = max(
                math.ceil((row_deleted_ts + trash_days * 86400 - now_ts) / 86400), 0)
        out.append(row)
    _json(h, 200, {"chats": out})


def _outcome_of(app, chat_id: str):
    """Receipts know what was proven. Nothing guessed."""
    try:
        from .. import receipts
        eng = Path(app.runtimes.eng)
        rec = receipts.load_receipt(eng, chat_id)
        if rec and rec.get("ok") and rec.get("proven"):
            return "proven"
    except Exception:                     # noqa: BLE001
        pass
    return None


def _model_of(app, chat_id: str) -> str:
    rt = app.runtimes.get(chat_id) if app.runtimes is not None else None
    if rt is not None:
        try:
            return str(rt.loop.llm.p.model)
        except Exception:                 # noqa: BLE001
            pass
    return ""


# ------------------------------------------------------------------ create -
def chats_create(h, app, body) -> None:
    rt = app.runtimes.open(task=body.get("task", "") or "chat")
    _json(h, 200, {"id": rt.chat_id, "lazy": True})


def _history_text(message: dict) -> str:
    if message.get("shown"):                 # A command's own text went to the model
        return str(message["shown"])
    text = message.get("content")
    if isinstance(text, list):
        text = " ".join(str(part.get("text", "")) for part in text
                        if isinstance(part, dict))
    return str(text if text is not None else "")


def _milliseconds(value) -> int:
    try:
        return max(0, round(float(value or 0) * 1000))
    except (TypeError, ValueError, OverflowError):
        return 0


def _call_arguments(call: dict) -> dict:
    raw_function = call.get("function")
    function = raw_function if isinstance(raw_function, dict) else {}
    arguments = function.get("arguments", call.get("parsed_arguments"))
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except (TypeError, ValueError):
            return {}
    return arguments if isinstance(arguments, dict) else {}


def _step_object(arguments: dict) -> str:
    for key in ("path", "cmd", "url"):
        value = arguments.get(key)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            return str(value)[:500]
    return ""


_LEGACY_STATUS = re.compile(r'\A\s*\{\s*"status"\s*:\s*"((?:\\.|[^"\\])*)"')


def _legacy_status(text: str) -> str:
    """Read a surviving serialized status, not a command or free-text guess."""
    match = _LEGACY_STATUS.match(text)
    if not match:
        return "ok"
    try:
        return json.loads(f'"{match.group(1)}"')
    except (ValueError, TypeError):
        return "ok"


def _tool_result(record: dict) -> tuple[str, str]:
    """Read status/output from the canonical tool result, without inferring it
    from a command line or rebuilding tool execution in the UI."""
    content = record.get("content")
    status = "ok"
    output = content
    if isinstance(content, dict):
        parsed = content
    elif isinstance(content, str):
        try:
            parsed = json.loads(content)
        except ValueError:
            parsed = None
    else:
        parsed = None
    if isinstance(parsed, dict) and isinstance(parsed.get("status"), str):
        if parsed["status"] != "ok":
            status = "failed"
        output = parsed.get("result") or parsed.get("error") or content
    elif isinstance(content, str):
        if _legacy_status(content) != "ok":
            status = "failed"
    if output is None:
        output = ""
    if not isinstance(output, str):
        output = json.dumps(output, ensure_ascii=False, default=str)
    return status, output[-4_000:]


def _with_commands(rows: list[dict], records: list[dict], last: int) -> list[dict]:
    """The typed commands and their answers, back at their places in the chat."""
    from ..review import found_problems
    said = []
    for r in records:
        if r.get("record") != "command" or not r.get("seq") or r["seq"] > last:
            continue
        at = {"ts": r.get("ts") or 0}
        if r.get("line"):
            said.append({"seq": r["seq"], "role": "user", "by": "user", "text": r["line"], **at})
        said.append({"seq": r["seq"] + 1, "role": "assistant", "by": "aura",
                     "text": r.get("text") or "", "plain": not r.get("markdown"),
                     **({"review": "found" if found_problems(r.get("text") or "") else "clean"}
                        if r.get("review") else {}), **at})
    return sorted(rows + said, key=lambda m: m["seq"]) if said else rows


def _visible_history(history: list[dict], notes) -> list[dict]:
    """Project the shared Session message tape for Desktop readback.

    Assistant tool_calls and role=tool results are the canonical per-turn
    record used by the CLI too. Results join calls by tool_call_id before
    paging, so a page boundary cannot break their association.
    """
    results = {str(message.get("tool_call_id")): message for message in history
               if message.get("role") == "tool" and message.get("tool_call_id")}
    projected = []
    for message in history:
        # Aura's notes to the model are not part of the conversation (the
        # terminal leaves them out of a reopened chat too)
        if message.get("role") in ("system", "tool") or notes.is_note(message):
            continue
        row = {"seq": _seq_of(message), "role": str(message.get("role", "")),
               "by": message.get("by") or ("user" if notes.is_users_words(message)
                                           else None),
               "text": _history_text(message), "ts": message.get("ts") or 0}
        if row["role"] == "user":
            from ..attach import shown
            row["text"], files = shown(notes.users_words({"content": row["text"]}))
            if files:
                row["attachments"] = files
        calls = message.get("tool_calls")
        if message.get("role") == "assistant" and isinstance(calls, list):
            steps = []
            for call in calls:
                if not isinstance(call, dict) or not call.get("id"):
                    continue
                call_id = str(call["id"])
                function = call.get("function") if isinstance(call.get("function"), dict) else {}
                result = results.get(call_id)
                status, output = _tool_result(result) if result is not None else ("running", "")
                from ..tui.cells import step_ended, step_words
                name = str(function.get("name") or call.get("name") or "tool")
                arguments = _call_arguments(call)
                if status == "ok" and result is not None:
                    status = step_ended(name, arguments, status, result.get("content"))
                step = {
                    "id": call_id,
                    "verb": name,
                    "object": _step_object(arguments),
                    "words": list(step_words(name, arguments, live=False)),
                    "status": status,
                    "started": _milliseconds(message.get("ts")),
                }
                if result is not None:
                    step["ended"] = _milliseconds(result.get("ts"))
                    if output:
                        step["output"] = output
                steps.append(step)
            if steps:
                row["steps"] = steps
        if row["role"] == "assistant" and not row["text"].strip() and not row.get("steps"):
            continue                    # A reply stopped before it said anything
        projected.append(row)
    return projected


# ------------------------------------------------------------------ read ---
def chat_read(h, app, chat_id: str, query) -> None:
    from .. import notes
    rt = app.runtimes.get(chat_id)
    from .. import session_store
    path, _ = session_store.resolve(Path(app.runtimes.eng), chat_id,
                                    everywhere=False, persist_cache=False)
    if rt is None and path is None:
        gone = next((s for s in session_store.trashed(Path(app.runtimes.eng)) if s["id"] == chat_id), None)
        if gone:
            _json(h, 410, {"code": "in_trash", "title": gone["title"],
                           "error": "this chat is in the trash"})
            return
        refuse(h, f"no such chat: {chat_id}")
        return
    # messages from the live runtime when open, else from the file
    if rt is not None:
        sess = rt.session
        settings = rt.settings()
    else:
        from ..sessions import Session
        assert path is not None  # Governed by the missing-chat refusal above.
        sess = Session(path, persist_view=False)
        settings = sess.settings or {}
    before = query.get("before")
    limit = query.get("limit", "100")
    before_i = int(before) if str(before or "").isdigit() else None
    limit_i = min(max(int(limit) if str(limit).isdigit() else 100, 1), 500)
    # Read-back is the visible conversation; model-only prompts are not messages.
    # A rolled Session's messages are only its bounded current-part projection.
    # Replay the canonical complete state for UI paging without changing that
    # model view. Preserve raw history across compactions; model-only summaries
    # stay metadata, never substitutes for the user's stored conversation.
    # Carries are pointers here, so their source rows appear once.
    from ..chat_parts import part_files
    history = sess.state_at_seq(sess.seq, preserve_history=True)["messages"] \
        if part_files(sess.path) or sess.compacts else sess.messages
    records = sess._records()
    msgs = _with_commands(_visible_history(history, notes), records, sess.seq)
    if before_i is not None:
        msgs = [m for m in msgs if _seq_of(m) < before_i]
    more = len(msgs) > limit_i
    msgs = msgs[-limit_i:]
    # The thinking is kept in the chat's file, not with the messages in memory
    thought = {r.get("seq"): r["reasoning_content"] for r in records
               if r.get("role") == "assistant" and r.get("reasoning_content")}
    for row in msgs:
        if row["role"] == "assistant" and row["seq"] in thought:
            row["reasoning"] = str(thought[row["seq"]])
    note = getattr(rt, "folder_note", "")
    if note:
        rt.folder_note = ""
    _json(h, 200, {
        "meta": {"id": chat_id, "note": note, "title": getattr(sess, "title", "") or "",
                 "settings": settings,
                 "branch_epoch": int(getattr(sess, "branch_epoch", 0) or 0),
                 "copy": str((getattr(sess, "flags", None) or {}).get("copy") or ""),
                 "workdir": str(_workspace_of(app, chat_id) or "")},
        "messages": msgs,
        "more": more,
        "earliest": msgs[0]["seq"] if msgs else None,
        "live": rt.live_snapshot() if rt is not None else None,
        "last_run": ({k: v for k, v in (getattr(rt, "last_run", None)
                                        or _saved_run(app, history, notes) or {}).items()
                      if k != "content"} or None) if before_i is None else None,
    })


def _saved_run(app, history: list[dict], notes) -> dict | None:
    """The end line of a saved chat's last task, from that task's receipt."""
    from ..receipts import _scrub, render_summary
    asked = next((m for m in reversed(history) if notes.is_users_words(m)), None)
    if asked is None or not asked.get("ts"):
        return None
    task, eng = _scrub(notes.users_words(asked))[:200].strip(), Path(app.runtimes.eng)
    for path in sorted((eng / "receipts").glob("*.json"), reverse=True)[:60]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (abs(float(data.get("started_ts") or 0) - float(asked["ts"])) > 30
                or not str(data.get("task") or "").strip()
                # a picture adds its own words after the text
                or not task.startswith(str(data["task"]).strip())):
            continue
        used = data.get("tokens") or {}
        stopped = "[STOPPED]" in _history_text(history[-1])[:40]
        return {"ok": not stopped and data.get("status") not in ("failed", "blocked"),
                "stopped": stopped, "tools": data.get("tool_calls"), "steps": data.get("steps"),
                "secs": round(max(0, float(data.get("finished_ts") or 0)
                                  - float(data["started_ts"])), 1),
                "tokens": [int(used.get("prompt") or 0), int(used.get("completion") or 0)],
                "cost": data.get("cost_usd"), "receipt": render_summary({**data, "_eng": str(eng)})}
    return None


def _seq_of(m) -> int:
    return int(m.get("seq") or 0)


# ---------------------------------------------------------------- actions --
def chat_activate_authorization(h, app, chat_id: str, body) -> None:
    rt = app.runtimes.get(chat_id)
    if rt is None:
        refuse(h, f"no such open chat: {chat_id}")
        return
    _json(h, 200, rt.activate_authorization())


def chat_messages(h, app, chat_id: str, body) -> None:
    attachments = body.get("attachments") or []
    from .files import store_get
    atts = []
    for attachment_id in attachments:
        if not isinstance(attachment_id, str):
            raise Refused("no such file")
        # Untrusted Desktop payloads carry upload IDs, never filesystem paths.
        # Resolve before opening the chat so a bad ID cannot load a session/model.
        path = store_get(Path(app.runtimes.eng), "attachments", attachment_id)
        # "<time>-<random>-<name>": the person's own file name is the last part
        atts.append({"path": str(path), "name": attachment_id.split("-", 2)[-1]})
    rt = _open_needed(h, app, chat_id)
    if rt is None:
        refuse(h, f"no such chat: {chat_id}")
        return
    res = rt.send(str(body["text"]), attachments=atts)
    h.answer(202, json.dumps(res).encode(), "application/json; charset=utf-8")


def chat_stop(h, app, chat_id: str, body) -> None:
    rt = app.runtimes.get(chat_id)
    if rt is None:
        refuse(h, f"no such chat: {chat_id}")
        return
    rt.stop()
    _json(h, 200, {"ok": True})


def chat_steer(h, app, chat_id: str, body) -> None:
    rt = app.runtimes.get(chat_id)
    if rt is None:
        refuse(h, f"no such chat: {chat_id}")
        return
    out = rt.steer(str(body["text"]))
    if not out.get("ok"):
        refuse(h, out.get("reason", "not running"))
        return
    _json(h, 200, {"ok": True})


def chat_take_back(h, app, chat_id: str, body) -> None:
    rt = app.runtimes.get(chat_id)
    if rt is None:
        refuse(h, f"no such chat: {chat_id}")
        return
    _json(h, 200, {"text": rt.take_back()})


def chat_retry(h, app, chat_id: str, body) -> None:
    rt = app.runtimes.get(chat_id)
    if rt is None:
        refuse(h, f"no such chat: {chat_id}")
        return
    if not rt.retry():
        refuse(h, "it couldn't start again: Aura is still working, or its stop flag is set")
        return
    _json(h, 200, {"ok": True})


class _Closed:
    """A project whose Aura isn't running: its chats are only files."""
    def __init__(self, eng):
        self.eng, self.leaving = Path(eng), set()

    def get(self, _chat):
        return None

    def close(self, _chat):
        return None


def _elsewhere(h, app, chat_id: str, action: str, body) -> bool:
    """`project` in the body: the chat belongs to another project. Its own
    running Aura changes it (it may have the chat open), else its files do."""
    project = body.get("project")
    if not project:
        return False
    from types import SimpleNamespace
    from ..runtime.remote import RemoteApiError
    from ..uiserver.attach import AttachError
    from .projects import project_rows, running_app
    row = next((r for r in project_rows(app) if r["id"] == project), None)
    if row is None:
        refuse(h, "that project isn't here any more")
        return True
    if row["here"]:
        return False
    rest = {k: v for k, v in body.items() if k not in ("id", "project")}
    try:
        there = running_app(Path(row["root"]))
        if there is not None:
            _json(h, 200, there.json("POST", f"/api/v1/chats/{chat_id}/{action}", rest))
            return True
    except RemoteApiError as e:
        refuse(h, (e.payload or {}).get("error") or e.message)
        return True
    except AttachError:
        refuse(h, f"the Aura of {row['name']} doesn't answer. Try again")
        return True
    _ACTIONS[action](h, SimpleNamespace(runtimes=_Closed(row["root"])), chat_id, rest)
    return True


def chat_seen(h, app, chat_id: str, body) -> None:  # POST chats:id/seen
    from ..runtime import chat_marks
    chat_marks.drop(app.runtimes.eng, chat_id, "fresh")
    _json(h, 200, {"ok": True})


def chat_rename(h, app, chat_id: str, body) -> None:
    if _elsewhere(h, app, chat_id, "rename", body):
        return
    sess = _session_of(app, chat_id)
    if sess is None:
        refuse(h, f"no such chat: {chat_id}")
        return
    sess.record_title(str(body["title"]), by="user")
    _json(h, 200, {"ok": True})


def chat_pin(h, app, chat_id: str, body) -> None:
    if _elsewhere(h, app, chat_id, "pin", body):
        return
    sess = _session_of(app, chat_id)
    if sess is None:
        refuse(h, f"no such chat: {chat_id}")
        return
    sess.record_flags(pinned=bool(body["on"]))
    _json(h, 200, {"ok": True})


def chat_archive(h, app, chat_id: str, body) -> None:
    if _elsewhere(h, app, chat_id, "archive", body):
        return
    sess = _session_of(app, chat_id)
    if sess is None:
        refuse(h, f"no such chat: {chat_id}")
        return
    sess.record_flags(archived=bool(body["on"]))
    _json(h, 200, {"ok": True})


def chat_delete(h, app, chat_id: str, body) -> None:
    if _elsewhere(h, app, chat_id, "delete", body):
        return
    from .. import session_store as SS
    from ..options import get as _oget
    eng = Path(app.runtimes.eng)
    rt = app.runtimes.get(chat_id)
    path = rt.session.path if rt is not None else None
    if path is None:
        path, _ = SS.resolve(eng, chat_id, everywhere=False)
        if path is None:
            raise Refused(f"no such chat: {chat_id}")
    rts = app.runtimes
    rts.leaving.add(chat_id)
    if getattr(rts, "bus", None) is not None:
        rts.bus.publish(chat_id, "chat_meta", {"deleted": True})   # Every window lists it anew

    def go():
        """A working chat first ends its step; until then it takes no messages."""
        from ..runtime import chat_marks
        lock = getattr(rts, "_registry", None) or contextlib.nullcontext()
        try:
            rts.close(chat_id)
            with lock:
                if chat_id in rts.leaving and path.exists():    # Not taken back meanwhile
                    SS.trash_chat(eng, path)
                    chat_marks.drop(eng, chat_id)
        finally:
            with lock:
                rts.leaving.discard(chat_id)
    if rt is not None and rt.running:
        rt.stop()
        threading.Thread(target=go, daemon=True, name="aura-delete").start()
    else:
        go()
    try:
        days = float(_oget("chats.trash_days"))
    except Exception:                          # noqa: BLE001
        days = 30.0
    _json(h, 200, {"ok": True, "trash_days": days})


def chat_restore(h, app, chat_id: str, body) -> None:
    if _elsewhere(h, app, chat_id, "restore", body):
        return
    from .. import session_store as SS
    eng = Path(app.runtimes.eng)
    with getattr(app.runtimes, "_registry", None) or contextlib.nullcontext():
        if chat_id in app.runtimes.leaving:      # It was still ending its step
            app.runtimes.leaving.discard(chat_id)
            _json(h, 200, {"ok": True})
            return
    if SS.restore_chat(eng, chat_id) is None:
        refuse(h, f"not in the trash: {chat_id}")
        return
    _json(h, 200, {"ok": True})


_ACTIONS = {"rename": chat_rename, "pin": chat_pin, "archive": chat_archive,
            "delete": chat_delete, "restore": chat_restore}


def chat_fork(h, app, chat_id: str, body) -> None:
    try:
        branch = app.runtimes.open(fork=(chat_id, int(body["seq"])))
    except Exception as e:                     # noqa: BLE001 - resolve errors land as refused
        refuse(h, str(e) or "no such chat")
        return
    _json(h, 200, {"id": branch.chat_id})


def chat_rewind(h, app, chat_id: str, body) -> None:
    rt = app.runtimes.get(chat_id)
    sess = rt.session if rt is not None else _session_of(app, chat_id)
    if sess is None:
        refuse(h, f"no such chat: {chat_id}")
        return
    seq = int(body["seq"])
    if rt is not None:
        result = rt.rewind(seq)       # Also revokes the live abandoned grants
    else:
        from ..last_state import rewind_honest_limits
        snap = sess.restore(seq)
        result = {"ok": True, "kept_in": Path(snap).name if snap else "",
                  "limits": rewind_honest_limits()}
    _json(h, 200, result)


def chat_export(h, app, chat_id: str, body) -> None:
    from .. import session_store as SS
    from ..session_titles import export_jsonl, export_markdown
    eng = Path(app.runtimes.eng)
    path, _ = SS.resolve(eng, chat_id, everywhere=False)
    if path is None and app.runtimes.get(chat_id) is not None:
        path = app.runtimes.get(chat_id).session.path
    if path is None:
        refuse(h, f"no such chat: {chat_id}")
        return
    fmt = str(body["format"])
    content = export_markdown(path, title=None) if fmt == "md" else export_jsonl(path)
    from ..secrets_guard import scrub_secrets
    content = scrub_secrets(content)       # Same export authority as export
    name = (path.stem + (".md" if fmt == "md" else ".jsonl"))
    from .files import store_put
    fid = store_put(eng, "artifacts", name, content.encode("utf-8"))
    _json(h, 200, {"file": fid, "name": name})


def chat_settings_get(h, app, chat_id: str, query) -> None:
    rt = app.runtimes.get(chat_id)
    if rt is not None:
        _json(h, 200, {**rt.settings(), "context": rt.context_numbers()})
        return
    # A saved chat that isn't open yet: its own file remembers its settings.
    from .. import session_store
    path, _ = session_store.resolve(Path(app.runtimes.eng), chat_id,
                                    everywhere=False, persist_cache=False)
    if path is None:
        refuse(h, f"no such chat: {chat_id}")
        return
    from ..options import get as option_get
    from ..runtime.chat import tool_switches
    from ..sessions import Session
    sess = Session(path, persist_view=False)
    out = dict(sess.settings or {})
    out["research"] = out.get("research") or option_get("research.mode")
    out["proof"] = "on" if "proof" in (out.get("features") or ()) else "off"
    kept = out.pop("tool_groups", None)
    kept = kept if isinstance(kept, dict) else {}
    chose = {word: {group for key, group in (("helper", "helpers"), ("web", "web"),
                                             ("findaway", "find"))
                    if isinstance(kept.get(key), dict) and kept[key].get(word) is True}
             for word in ("on", "off", "auto")}
    out.update(tool_switches(chose["on"], chose["off"], chose["auto"]))
    from ..sandbox import here
    state = getattr(sess, "chat_state", None) or {}
    out["sandbox_here"] = here()
    out["sandbox"] = ("on" if state.get("sandbox_box", option_get("sandbox.required"))
                      else "auto" if out["sandbox_here"] else "none")
    out.update(title=getattr(sess, "title", "") or "", id=chat_id)
    _json(h, 200, out)


def chat_settings_post(h, app, chat_id: str, body) -> None:
    rt = _open_needed(h, app, chat_id)      # Changing one opens a saved chat, like sending
    if rt is None:
        refuse(h, f"no such chat: {chat_id}")
        return
    out = rt.set(dict(body["set"]), permanent=bool(body.get("permanent")))
    if not out.get("ok"):
        _json(h, 409 if out.get("reason") == "running" else 404, out)
        return
    _json(h, 200, {"ok": True})


def _plan_names(app, chat_id: str) -> tuple[str, str]:
    session = _session_of(app, chat_id)          # The plan is kept under the chat's file name
    return (Path(session.path).stem if session is not None else "", chat_id)


def _plan_root(app, chat_id: str):
    rt = app.runtimes.get(chat_id) if app.runtimes is not None else None
    return getattr(getattr(rt, "loop", None), "root", None) or _workspace_of(app, chat_id)


def plan_change(h, app, chat_id: str, body) -> None:  # POST chats:id/plan
    from .. import plan_file as PF
    ws = _plan_root(app, chat_id)
    chat = next((n for n in _plan_names(app, chat_id)
                 if ws is not None and PF.entry_of(ws, n, ("open", "draft", "done"))), "")
    try:
        why = PF.user_change(ws, chat, body["action"], str(body.get("id") or ""), str(body.get("was") or ""),
                             str(body.get("text") or ""), str(body.get("phase") or "")) if chat \
            else "this chat has no plan any more"
    except (OSError, UnicodeDecodeError) as e:
        why = f"the plan file couldn't be saved ({type(e).__name__})"
    _json(h, 409 if why else 200, {"ok": not why, **({"error": why} if why else {})})


def _plan_of(ws, app, chat_id: str) -> dict | None:
    """The chat's plan file as the panel shows it (also when it is finished)."""
    from .. import plan_file as PF
    for chat in _plan_names(app, chat_id):
        e = PF.entry_of(ws, chat, ("open", "draft", "done"))
        p = PF.load(e)
        if p is not None:
            return {"done": p.done, "total": len(p.steps), "dir": str(ws), "title": p.title, "file": str(p.path),
                    "state": e["state"], "progress": p.progress(), "decisions": p.decisions,
                    "saved": PF._dir(ws).resolve() not in p.path.resolve().parents,
                    "phase": p.now.phase if p.now else -1, "phases": p.phases,
                    "items": [{"id": s.id, "text": s.text, "status": s.status, "note": s.note, "phase": s.phase,
                               "details": PF.details(p, s)} for s in p.steps]}
    return None


def plans_open(h, app, query) -> None:  # GET plans — started, not finished, for a new chat
    from .. import plan_file as PF
    from .safety import _eng
    _json(h, 200, {"plans": PF.unfinished(_eng(app))[:3]})


def chat_todo(h, app, chat_id: str, query) -> None:
    from .. import todo
    ws = _plan_root(app, chat_id)
    items = []
    plan = _plan_of(ws, app, chat_id) if ws is not None else None
    if plan is not None:
        _json(h, 200, plan)
        return
    if ws is not None:
        # 0.2.5's todo store is an append-only history scoped by chat; the
        # panel forces it on (opening the panel IS asking) and adopts
        # legacy chat-less records as this chat's.
        latest: dict = {}
        session = _session_of(app, chat_id)
        names = {"", chat_id, Path(session.path).stem if session is not None else ""}
        for rec in todo._load_history(ws, None):
            if rec.get("chat", "") in names:
                latest[rec["id"]] = rec
        items = [r for r in latest.values() if r.get("status") != "archived"]
    done = sum(1 for it in items if it.get("status") == "done")
    _json(h, 200, {"done": done, "total": len(items), "dir": str(ws or ""),
                   "items": [{"id": it.get("id"), "text": it.get("text", ""),
                              "status": it.get("status")} for it in items]})


def chat_changed(h, app, chat_id: str, query) -> None:  # GET chats:id/changed
    _json(h, 200, {"files": _changed_rows(app, chat_id)})


def _last_answer(app, chat_id: str) -> float:
    """When the person sent their last message to this chat."""
    session = _session_of(app, chat_id)
    asked = [r.get("ts") or 0 for r in (session._records() if session is not None else [])
             if r.get("role") == "user" and r.get("by") != "aura"
             and not str(r.get("content") or "").startswith(("[ASK] ", "[CHANGE] "))]
    return float(asked[-1]) if asked else 0.0


def _changes(app, chat_id: str, since: float = 0) -> list[dict]:
    """What this chat changed, by its own record: edits, new files, deletions."""
    from ..checkpoints import gone_files
    from ..shadow_bridge import _shadow_dir, changed_files
    root = _workspace_of(app, chat_id)
    if root is None or app.runtimes is None:
        return []
    root, eng = Path(root), Path(app.runtimes.eng)
    rows = changed_files(_shadow_dir(eng), root, chat_id, since)
    listed = {r["path"] for r in rows}
    rows += [{"path": name, "ts": ts, "add": 0, "del": 0, "hunks": [], "gone": True, "removed": True}
             for name, ts in gone_files(root, eng, chat_id, since).items() if name not in listed]
    return sorted(rows, key=lambda r: -r["ts"])


def _changed_rows(app, chat_id: str) -> list[dict]:
    root = _workspace_of(app, chat_id)
    rows = []
    for row in _changes(app, chat_id):
        row.pop("hunks")
        if row.get("binary") or row.get("removed"):   # Lines mean nothing here
            del row["add"], row["del"]
        if _openable(root, row["path"]) is not None:
            row["open"] = True                        # The page shows an Open button
        rows.append(row)
    return rows


def _openable(root, name: str):
    """The real path of a document or picture inside the workspace, or None."""
    if root is None or not is_doc(name):
        return None
    base = Path(root).resolve()
    given = base / name
    if given.is_symlink() or not given.is_file():
        return None
    target = given.resolve()
    return target if base in target.parents and is_doc(target) else None


def open_changed(h, app, chat_id: str, body) -> None:  # POST chats:id/open-file
    """Open one file from this chat's Changed list, never any other path."""
    name = str(body.get("path", ""))
    row = next((r for r in _changed_rows(app, chat_id) if r["path"] == name), None)
    target = _openable(_workspace_of(app, chat_id), name) if row else None
    if target is None:
        _json(h, 404, {"ok": False, "error": "that file is not here any more"})
        return
    why = open_file(target)
    _json(h, 200, {"ok": not why, **({"error": why} if why else {})})


def _since(app, chat_id: str, scope) -> float:
    return _last_answer(app, chat_id) if str(scope or "") == "last" else 0.0


def chat_diff(h, app, chat_id: str, query) -> None:  # GET chats:id/diff?scope=last
    from ..shadow_bridge import _shadow_dir, next_undo
    root = _workspace_of(app, chat_id)
    if root is None or app.runtimes is None:
        refuse(h, "no workspace")
        return
    files = _changes(app, chat_id, _since(app, chat_id, query.get("scope")))
    for row in files:
        row["hunks"] = [{**hunk, "state": "open"} for hunk in row["hunks"]]
    undo: dict = {}
    for r in next_undo(_shadow_dir(Path(app.runtimes.eng)), Path(root), chat_id):
        undo.setdefault(r["file"], r["before"] is None)
    _json(h, 200, {"files": files,
                   "undo": [{"path": name, "removes": made} for name, made in undo.items()],
                   "limits": "Undo takes back Aura's last edit. Only files change: "
                             "the chat stays as it is."})


def diff_hunk(h, app, chat_id: str, body) -> None:  # POST chats:id/diff/hunk — Part C 673
    from ..shadow_bridge import _shadow_dir, Refused, keep_hunk, revert_hunk
    action = str(body.get("action", "drop"))
    path = str(body.get("path", ""))
    hunk = str(body.get("hunk", ""))
    since = _since(app, chat_id, body.get("scope"))
    root = _workspace_of(app, chat_id)
    if root is None or app.runtimes is None:
        refuse(h, "no workspace")
        return
    shadow = _shadow_dir(Path(app.runtimes.eng))
    try:
        if action == "keep":                 # Leaves the list; the file is not touched
            keep_hunk(root, root / path, hunk, shadow, chat_id, since)
        else:
            revert_hunk(root, root / path, hunk, shadow, chat_id, since)
    except Refused as e:
        refuse(h, str(e))
        return
    _json(h, 200, {"ok": True})


def undo_step(h, app, chat_id: str, body) -> None:  # POST chats:id/undo-step — Part C 674
    from ..shadow_bridge import undo_step as _undo, _shadow_dir, Refused
    root = _workspace_of(app, chat_id)
    if root is None or app.runtimes is None:
        refuse(h, "no workspace")
        return
    step = int(body.get("step", 0) or 0)
    shadow = _shadow_dir(Path(app.runtimes.eng))
    try:
        restored = _undo(shadow, root, chat_id, step)
        if not restored:
            raise Refused("there is no edit left to undo in this chat")
    except Refused as e:
        refuse(h, str(e))
        return
    _json(h, 200, {"ok": True, "restored": restored})


def history_list(h, app, query) -> None:  # GET history — what you typed, per project
    from ..tui.history import load
    q = str(query.get("q", "") or "").lower()
    items = load(Path(app.runtimes.eng))
    if q:
        items = [t for t in items if q.lower() in t.lower()]
    _json(h, 200, {"history": items[-200:]})


def _workspace_of(app, chat_id: str):
    rt = app.runtimes.get(chat_id) if app.runtimes is not None else None
    if rt is not None:
        try:
            return rt.workspace          # The fs jail's root — where writes land
        except Exception:                 # noqa: BLE001
            pass
    from .. import paths
    eng = Path(app.runtimes.eng) if app.runtimes is not None else None
    if eng is None:
        return None
    from .. import session_store
    from ..runtime.separate_copy import folder_for
    from ..sessions import Session
    path, _ = session_store.resolve(eng, chat_id, everywhere=False, persist_cache=False)
    folder = folder_for(eng, Session(path, persist_view=False))[0] if path else None
    return folder or paths.workspace_for(eng)


def _open_needed(h, app, chat_id: str):
    rt = app.runtimes.get(chat_id)
    if rt is None:
        try:
            rt = app.runtimes.open(chat_id)     # Resolve by id
        except Exception:                       # noqa: BLE001
            return None
    return rt


def _session_of(app, chat_id: str):
    rt = app.runtimes.get(chat_id)
    if rt is not None:
        return rt.session
    from .. import session_store
    path, _ = session_store.resolve(Path(app.runtimes.eng), chat_id, everywhere=False)
    if path is None:
        return None
    from ..sessions import Session
    return Session(path)
