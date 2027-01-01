"""todo.py

A plan the user started or asked for is a file (plan_file.py): these functions
read and change that one. Without a file, a list kept in the notebook's
`todos.jsonl` serves two cases only: deep research, which plans its questions
for one run, and chats from before plans were files. One record per change:
{id, text, status: pending|in_progress|done|archived, ts, chat}.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

TODO_FILE = "todos.jsonl"
TODO_INSTRUCTION = """Planning discipline: for any multi-step task, FIRST write
the plan with todo_write (action=make), then work through it — set
in_progress when starting a step, done when it's finished. The operator sees
the checklist live, and it is shown to you every step."""

STATUS_ORDER = {"pending": 0, "in_progress": 1, "done": 2}


def _todo_path(root: Path) -> Path:
    return Path(root) / TODO_FILE


def plan_on() -> bool:
    """The user's plan switch for this chat. Never raises."""
    try:
        from . import features
        return features.enabled("plan")
    except Exception:                                # noqa: BLE001
        return False


def _load(root: Path, chat: str = "", force: bool = False) -> list[dict]:
    """This chat's current plan: the LATEST record per id (the file is an
    append-only history — every status change appends a line), archived items
    hidden, first-seen order kept. Public alias: load_items.
    """
    from . import plan_file as PF
    p = PF.of(root, chat)
    if p is not None:
        return [{"id": s.id, "text": s.text, "status": s.status, "note": s.note,
                 "phase": p.phases[s.phase], "chat": chat} for s in p.steps]
    if not chat or not (force or plan_on()):
        return []
    latest: dict[str, dict] = {}
    for rec in _load_history(root, chat):
        latest[rec["id"]] = rec          # Dict keeps first-seen order
    return [r for r in latest.values() if r.get("status") != "archived"]


def _load_history(root: Path, chat: str | None = None) -> list[dict]:
    """Every todo record ever written (for one chat when named), in file order."""
    p = _todo_path(root)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("record") == "todo" and (chat is None or rec.get("chat") == chat):
            out.append(rec)
    return out


load_items = _load  # Public alias for loop injection


def _append(root: Path, rec: dict) -> None:
    p = _todo_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _next_id(items: list[dict]) -> str:
    nums = [int(i["id"][1:]) for i in items
            if i["id"].startswith("T") and i["id"][1:].isdigit()]
    return f"T{max(nums, default=0) + 1}"


def archive_done(root: Path, chat: str = "") -> int:
    """A new task starts: the finished steps of earlier tasks leave this chat's
    plan. Open steps stay. Returns how many were archived. A plan file keeps
    its finished steps.
    """
    from . import plan_file as PF
    if PF.of(root, chat) is not None:
        return 0
    n = 0
    for it in _load(root, chat, force=True):
        if it.get("status") == "done":
            _append(root, {"record": "todo", "ts": round(time.time(), 3), "chat": chat,
                           "id": it["id"], "text": it["text"], "status": "archived"})
            n += 1
    return n


def plan_open(root: Path, chat: str = "") -> bool:
    """An accepted plan (plan mode) still has steps to do in this chat — read
    from the file, so it goes on after Aura was closed."""
    if not chat:
        return False
    from . import plan_file as PF
    if PF.of(root, chat) is not None:
        return True
    planned = {r["id"] for r in _load_history(root, chat) if r.get("plan")}
    return any(i["id"] in planned and i["status"] != "done"
               for i in _load(root, chat, force=True))


def drop_plan(root: Path, chat: str) -> None:
    """All of this chat's steps leave the list (a new plan, or the user is done).
    """
    from . import plan_file as PF
    PF.close(root, chat)
    for it in _load(root, chat, force=True) if chat else []:
        _append(root, {"record": "todo", "ts": round(time.time(), 3), "chat": chat,
                       "id": it["id"], "text": it["text"], "status": "archived"})


def made_at(root: Path, chat: str = "") -> dict[str, float]:
    """When each shown step of this chat was added (an id reused after archiving
    counts from its new add)."""
    out: dict[str, float] = {}
    from . import plan_file as PF
    e = PF.entry_of(root, chat)
    if PF.load(e) is not None:
        at = float(e.get("started") or e.get("ts") or 0)
        return {s.id: at for s in PF.load(e).steps}
    for rec in _load_history(root, chat):
        if rec.get("status") == "archived":
            out.pop(rec["id"], None)
        else:
            out.setdefault(rec["id"], float(rec.get("ts") or 0))
    return out


def render_checklist(items: list[dict]) -> str:
    """."""
    if not items:
        return "(no todos)"
    marks = {"pending": "[ ]", "in_progress": "[~]", "done": "[x]"}
    lines = []
    for it in sorted(items, key=lambda i: (STATUS_ORDER.get(i["status"], 0),
                                           int(i["id"][1:])
                                           if i["id"][1:].isdigit() else 0)):
        mark = marks.get(it["status"], "[?]")
        if it["status"] == "done":
            lines.append(f" {mark} {it['id']} {it['text']} (done)")
        elif it["status"] == "in_progress":
            lines.append(f">{mark} {it['id']} {it['text']}")
        else:
            lines.append(f" {mark} {it['id']} {it['text']}")
    return "\n".join(lines)


def _on_the_file(mediator, root: Path, chat: str, action: str, args: dict) -> str:
    """todo_write on a plan file. A tick carries what was really done for it. The
    answers are short.
    """
    from . import plan_file as PF
    from .plan_flow import outline
    text = str(args.get("text") or "").strip()
    if action == "make":
        o = outline(text) or outline("## Plan\n" + text)
        if o is None:
            return "error: no steps found — write '## Phase 1: name' headings with '- [ ] step' lines"
        p = PF.create(root, chat, str(args.get("title") or "") or o.title or "Plan", o.phases)
        mediator.plan_forced = True
        return f"The plan is a file now: {p.path} ({len(p.steps)} steps)"
    if action == "clear_done":
        return "finished steps stay in the plan's file"
    if action in ("add", "decision") and not text:
        return "error: empty text"
    if action == "add":
        return "added · " + PF.add_step(root, chat, text, str(args.get("phase") or "")).progress()
    if action == "decision":
        PF.add_decision(root, chat, text)
        return "noted in the plan"
    if action not in ("status", "set", "edit", "remove"):
        return f"error: unknown action '{action}' (make|add|status|edit|remove|decision)"
    step = PF.find(root, chat, str(args.get("id") or ""))
    short = f"{step.id} {step.text[:48]}{'…' if len(step.text) > 48 else ''}" if step else ""
    if step is None:
        return f"error: no step {args.get('id')} — the plan now:\n" + PF.block(PF.of(root, chat, PF.WORKED_ON))
    if action in ("edit", "remove"):
        if action == "edit" and not text:
            return "error: empty text"
        left = PF.change_step(root, chat, step, text if action == "edit" else None)
        return (("changed" if action == "edit" else "taken out") + f" · {left.progress()}"
                if left and left.now else "the plan has no open steps left")
    status = str(args.get("status") or "pending").lower()
    if status not in STATUS_ORDER:
        return f"error: bad status '{status}' (pending|in_progress|done)"
    note, said = "", ""
    was_done = step.status == "done"
    if status == "done" and (not was_done or step.note == "not checked"):
        look = getattr(mediator, "plan_proof", None)
        note, failed = look() if callable(look) else ("not checked", "")
        tried = getattr(mediator, "_plan_failed_tick", None)
        if failed and tried != step.text:
            mediator._plan_failed_tick = step.text
            return (f"not ticked: the last check failed ({failed}). Fix it and check again, or tell the user. "
                    f"If it has nothing to do with this step, tick it once more: it is then marked not checked")
        if note == "not checked":
            said = "\nNothing was done or checked for this step since the last one, so it says \"not checked\"."
    elif status == "done":
        return f"{short}: already done ({step.note})"
    p = PF.set_status(root, chat, step, status, note)
    if status == "done" and was_done:
        return f"{short}: {note}"
    if status == "done" and p is not None:
        mine = p.of_phase(step.phase)
        if p.now is None:
            mediator.plan_finished = {
                "title": p.title, "steps": len(p.steps), "path": str(p.path),
                "unchecked": [s.text for s in p.steps if s.note == "not checked"]}
            return "Every step is done: the plan is finished. Tell the user in short what was made." + said
        if mine and all(s.status == "done" for s in mine) and len(p.phases) > 1:
            said += (f"\n{p.phases[step.phase] or 'This phase'} is finished. Check it as a whole now (its tests, or "
                     "open what was made), fix what is wrong, then go on with the next phase.")
    return f"{short}: {status.replace('_', ' ')}" + (f" ({note})" if note else "") + \
        (f" · {p.progress()}" if p else "") + said


def register_todo(mediator, fs_dispatch: dict, root) -> None:
    """Wire todo_write through the mediator."""
    from .mediator import BlastRadius, ToolSpec

    root = Path(root)

    def todo_write(args) -> str:
        chat = str(getattr(mediator, "plan_chat", "") or "")
        force = bool(getattr(mediator, "plan_forced", False))
        if not chat:
            return "error: no chat to keep a plan for"
        action = (args.get("action") or "add").lower()
        from . import plan_file as PF
        if action == "make" or PF.of(root, chat, PF.WORKED_ON) is not None:
            return _on_the_file(mediator, root, chat, action, args)
        if not (force or plan_on()):
            return ("there is no plan in this chat. Work without one, or, when the user asked for a plan "
                    "or a checklist, write it: action=make with the whole plan in text")
        items = _load(root, chat, force)
        if action == "add":
            text = str(args["text"]).strip()
            if not text:
                return "error: empty text"
            rec = {"record": "todo", "ts": round(time.time(), 3), "chat": chat,
                   # Numbered after the steps shown
                   "id": _next_id(items), "text": text,
                   "status": "pending"}
            _append(root, rec)
            items.append(rec)
        elif action in ("status", "set"):
            tid = str(args.get("id", "")).strip()
            status = str(args.get("status", "pending")).lower()
            if status not in STATUS_ORDER:
                return f"error: bad status '{status}' (pending|in_progress|done)"
            want = tid.upper() if tid.upper().startswith("T") else f"T{tid}"
            target = next((i for i in items if i["id"].upper() == want), None)
            if target is not None:
                tid = target["id"]
            if target is None:
                return f"error: no todo {tid}"
            rec = {"record": "todo", "ts": round(time.time(), 3), "chat": chat,
                   "id": tid, "text": target["text"], "status": status}
            _append(root, rec)
            target["status"] = status
        elif action == "clear_done":
            for it in items:
                if it["status"] == "done":
                    _append(root, {"record": "todo", "ts": round(time.time(), 3),
                                   "chat": chat, "id": it["id"], "text": it["text"],
                                   "status": "archived"})
            items = [i for i in _load(root, chat, force) if i["status"] != "archived"]
        else:
            return f"error: unknown action '{action}' (add|status|clear_done)"
        return render_checklist(_load(root, chat, force))

    mediator.register(ToolSpec("todo_write", BlastRadius.WRITE, lambda a: None), plan_safe=True)
    fs_dispatch["todo_write"] = todo_write


def shown_block(root: Path, chat: str, items: list[dict]) -> str:
    """The plan for the model, at every step."""
    from . import plan_file as PF
    p = PF.of(root, chat)
    if p is None:
        return render_block(items)
    out = PF.block(p, PF.user_edited(root, chat, ("open",)))
    PF.seen(root, chat)
    return out


def render_block(items: list[dict]) -> str:
    """."""
    return ("[TODO STATE — externalized plan; keep it updated]\n"
            + render_checklist(items))
