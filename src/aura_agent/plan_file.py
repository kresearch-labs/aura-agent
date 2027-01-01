"""plan_file.py — A plan the user can open.

    # Online shop
    - [x] Make the folder (done: changed app.py)
    - [ ] Change quantity
    ## Decisions
    - Prices in rupees only
    ## Next
    Change quantity

Aura changes only its own marks (the boxes, the note behind a step, Progress,
Next); every other line stays as it is.

It lives in the project's notes (plan-files/) until the user saves it in the
project. index.json there says which chat works on which plan; a plan is never
picked up by another chat unless the user says so.

States: draft (written in plan mode, not started) · open · done · closed.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

DIR = "plan-files"
MAX_STEPS = 200

_ITEM = re.compile(r"^(\s{0,3}[-*+]\s+\[)([ xX~])(\]\s+)(.*?)\s*$")
_HEAD = re.compile(r"^##\s+(.+?)\s*$")
_MARKS = re.compile(r"\s*(?:✓(?:\s*\(not checked\))?|←\s*working here)\s*$")
_NOTE = re.compile(r"\s+\((checked|done|not checked)((?::[^()]*)?)\)$")
_STATUS = {" ": "pending", "~": "in_progress", "x": "done"}
_CHAR = {v: k for k, v in _STATUS.items()}


@dataclass
class Step:
    id: str
    text: str
    status: str
    note: str
    phase: int
    line: int


@dataclass
class Plan:
    path: Path
    title: str = ""
    phases: list[str] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    heads: dict[int, int] = field(default_factory=dict)     # Phase -> its line
    parts: dict[str, int] = field(default_factory=dict)     # "decisions" / "next" -> its line

    @property
    def done(self) -> int:
        return sum(s.status == "done" for s in self.steps)

    @property
    def now(self) -> Step | None:
        return next((s for s in self.steps if s.status == "in_progress"),
                    next((s for s in self.steps if s.status != "done"), None))

    def of_phase(self, n: int) -> list[Step]:
        return [s for s in self.steps if s.phase == n]

    def progress(self) -> str:
        at = self.now
        phase = f"phase {at.phase + 1} of {len(self.phases)} · " if at and len(self.phases) > 1 else ""
        return f"{phase}{self.done}/{len(self.steps)} done"


# ------------------------------------------------------------- reading --
def parse(text: str, path: Path) -> Plan:
    p = Plan(path, lines=text.replace("\r\n", "\n").split("\n"))
    part, head, code = "", None, False
    for i, ln in enumerate(p.lines):
        if ln.lstrip().startswith("```"):
            code = not code
        if code:
            continue
        if ln.startswith("# ") and not p.title:
            p.title = ln[2:].strip()
            continue
        m = _HEAD.match(ln)
        if m:
            name = _MARKS.sub("", m.group(1))
            part = name.lower() if name.lower() in ("decisions", "next") else ""
            head = None if part else (name, i)
            if part:
                p.parts[part] = i
            continue
        m = _ITEM.match(ln)
        if m and not part:
            if head is not None or not p.phases:
                p.phases.append(head[0] if head else "")
                if head:
                    p.heads[len(p.phases) - 1] = head[1]
                head = None
            words, note = m.group(4), ""
            n = _NOTE.search(words)
            if n:
                words, note = words[:n.start()], n.group(0).strip()[1:-1]
            p.steps.append(Step(f"T{len(p.steps) + 1}", words, _STATUS[m.group(2).lower()], note,
                                len(p.phases) - 1, i))
        elif part == "decisions" and ln.strip().startswith(("-", "*")):
            p.decisions.append(ln.strip()[1:].strip())
    p.steps = p.steps[:MAX_STEPS]
    return p


def _refresh(p: Plan) -> list[str]:
    """The lines with Aura's own marks brought up to date."""
    lines, at = list(p.lines), p.now
    for n, i in p.heads.items():
        steps = p.of_phase(n)
        mark = ""
        if steps and all(s.status == "done" for s in steps):
            mark = " ✓" if any(s.note.startswith("checked") for s in steps) else " ✓ (not checked)"
        elif at is not None and at.phase == n and p.done + sum(s.status == "in_progress" for s in p.steps):
            mark = " ← working here"
        lines[i] = f"## {p.phases[n]}{mark}"
    says = f"Progress: {p.progress()}"
    i = next((k for k, ln in enumerate(lines[:12]) if ln.startswith("Progress: ")), None)
    if i is not None:
        lines[i] = says
    if "next" in p.parts:
        a = p.parts["next"] + 1
        b = next((k for k in range(a, len(lines)) if lines[k].startswith("## ")), len(lines))
        lines[a:b] = [at.text if at else "Nothing: the plan is finished.", *([""] if b < len(lines) else [])]
    return lines


# --------------------------------------------------------------- index --
def _dir(root) -> Path:
    return Path(root) / DIR


def _index(root) -> dict:
    from .save_file import read_text
    try:
        d = json.loads(read_text(_dir(root) / "index.json"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _change_index(root, name: str, **vals) -> None:
    from .save_file import lock, write_text
    f = _dir(root) / "index.json"
    with lock(f):
        d = _index(root)
        d[name] = {**d.get(name, {}), **vals}
        write_text(f, json.dumps(d, ensure_ascii=False, indent=1))


def entries(root) -> list[dict]:
    """Every plan of this project whose file is still there, newest first."""
    out = [{"name": n, **e} for n, e in _index(root).items()
           if isinstance(e, dict) and Path(str(e.get("path") or "")).is_file()]
    return sorted(out, key=lambda e: float(e.get("ts") or 0), reverse=True)


def entry_of(root, chat: str, states=("open",)) -> dict | None:
    """The chat's plan in the first of these states it has one in."""
    mine = [e for e in entries(root) if chat and e.get("chat") == chat]
    return next((e for st in states for e in mine if e.get("state") == st), None)


WORKED_ON = ("open", "done")         # A finished plan can still be checked, or get one more step


def load(e: dict | None) -> Plan | None:
    """The plan as its file says now; None when it can't be read or has no steps."""
    from .save_file import read_text
    if e is None:
        return None
    try:
        p = parse(read_text(Path(e["path"])), Path(e["path"]))
    except (OSError, UnicodeDecodeError):
        return None
    return p if p.steps else None


def of(root, chat: str, states=("open",)) -> Plan | None:
    return load(entry_of(root, chat, states))


def unfinished(root) -> list[dict]:
    """Started plans with steps left, for "Continue it here?" in a new chat."""
    out = []
    for e in entries(root):
        p = load(e) if e.get("state") == "open" else None
        if p and p.now:
            out.append({"name": e["name"], "title": p.title, "progress": p.progress(), "chat": e.get("chat", "")})
    return out


def is_plan(root, path) -> bool:
    p = Path(path)
    return p.suffix.lower() == ".md" and any(
        Path(str(e["path"])) == p and e.get("state") in ("open", "draft") for e in entries(root))


# -------------------------------------------------------------- making --
def _name(root, title: str) -> str:
    base = re.sub(r"[^\w]+", "-", title.lower(), flags=re.UNICODE).strip("-_")[:40].strip("-_") or "plan"
    if re.fullmatch(r"con|prn|aux|nul|com\d|lpt\d", base):
        base = "plan-" + base
    taken, name, n = _index(root), base, 1
    while name in taken or (_dir(root) / f"{name}.md").exists():
        n += 1
        name = f"{base}-{n}"
    return name


def render(title: str, phases: list[tuple[str, list[tuple[str, list[str]]]]]) -> str:
    out = [f"# {title}", "", "Progress: ", ""]
    for name, steps in phases:
        if name:
            out.append(f"## {name}")
        for text, subs in steps:
            out.append(f"- [ ] {text}")
            out += [f"  - {s}" for s in subs]
        out.append("")
    out += ["## Decisions", "", "## Next", "", ""]
    return "\n".join(out)


def create(root, chat: str, title: str, phases, state: str = "open") -> Plan | None:
    """A new plan for this chat."""
    from .save_file import write_text
    old = entry_of(root, chat, ("draft",))
    if old is not None:
        was = load(old)
        if state == "draft" and was and old.get("plan") == _hash(render("", phases)):
            return was                             # The same answer, looked at twice
        _change_index(root, old["name"], state="closed", chat="")
        try:
            Path(old["path"]).unlink()
        except OSError:
            pass
    if state == "open":
        close(root, chat)
    title = " ".join(str(title).split())[:80] or "Plan"
    name = _name(root, title)
    path = (_dir(root) / f"{name}.md").resolve()
    p = parse(render(title, phases), path)
    if not p.steps:
        return None
    text = "\n".join(_refresh(p))
    write_text(path, text)
    _change_index(root, name, path=str(path), title=title, chat=chat, state=state,
                  ts=round(time.time(), 3), hash=_hash(text), plan=_hash(render("", phases)))
    return parse(text, path)


def start(root, chat: str) -> Plan | None:
    """The draft this chat planned, as the user left it, becomes the work."""
    e = entry_of(root, chat, ("draft",))
    p = load(e)
    if p is None:
        return None
    close(root, chat)
    _change_index(root, e["name"], state="open", started=round(time.time(), 3))
    return p


def close(root, chat: str) -> None:
    e = entry_of(root, chat)
    if e is not None:
        _change_index(root, e["name"], state="closed")


def take(root, chat: str, name: str) -> Plan | None:
    """The user continues a plan in this chat: it moves here."""
    e = next((x for x in entries(root) if x["name"] == name and x.get("state") in ("open", "closed")), None)
    p = load(e)
    if p is None:
        return None
    if e.get("chat") != chat:
        close(root, chat)
    _change_index(root, name, chat=chat, state="open", ts=round(time.time(), 3))
    return p


def save_in(root, chat: str, folder) -> Path | None:
    from .save_file import write_text
    e = entry_of(root, chat, ("open", "draft", "done"))
    if e is None:
        return None
    at, folder = Path(e["path"]), Path(folder).resolve()
    if folder in at.parents and _dir(root).resolve() not in at.parents:
        return at
    to, n = folder / "PLAN.md", 1
    while to.exists():
        n += 1
        to = folder / f"PLAN-{n}.md"
    write_text(to, at.read_text(encoding="utf-8"))
    _change_index(root, e["name"], path=str(to))
    at.unlink(missing_ok=True)
    return to


# ------------------------------------------------------------ changing --
def _edit(root, chat: str, change) -> Plan | None:
    """One read-change-save. change(plan) edits plan.lines (and may add lines)."""
    from .save_file import lock, read_text, write_text
    e = entry_of(root, chat, WORKED_ON)
    if e is None:
        return None
    path = Path(e["path"])
    with lock(_dir(root) / f"{e['name']}.md"):
        p = parse(read_text(path), path)
        change(p)
        p = parse("\n".join(p.lines), path)
        text = "\n".join(_refresh(p))
        write_text(path, text)
        p = parse(text, path)
        _change_index(root, e["name"], hash=_hash(text), seen={s.id: s.text for s in p.steps},
                      state="done" if p.steps and p.now is None else "open")
    return p


def user_edited(root, chat: str, states=("open", "draft")) -> bool:
    """The file isn't as Aura last wrote it."""
    from .save_file import read_text
    e = entry_of(root, chat, states)
    try:
        return e is not None and _hash(read_text(Path(e["path"]))) != e.get("hash")
    except (OSError, UnicodeDecodeError):
        return False


def find(root, chat: str, id: str) -> Step | None:
    """The step the model means: by the number it was shown, also when the
    user moved steps around since."""
    e = entry_of(root, chat, WORKED_ON)
    p = load(e)
    if p is None:
        return None
    want = id.strip().upper()
    want = want if want.startswith("T") else f"T{want}"
    meant = (e.get("seen") or {}).get(want)
    step = next((s for s in p.steps if s.id == want), None)
    if meant and (step is None or step.text != meant):
        return next((s for s in p.steps if s.text == meant), None)
    return step


def seen(root, chat: str) -> None:
    e, p = entry_of(root, chat), of(root, chat)
    if p is None:
        return
    now = {s.id: s.text for s in p.steps}
    if e.get("seen") != now or user_edited(root, chat, ("open",)):
        from .save_file import read_text
        _change_index(root, e["name"], seen=now, hash=_hash(read_text(p.path)))


def set_status(root, chat: str, step: Step, status: str, note: str = "") -> Plan | None:
    def change(p: Plan) -> None:
        s = next((x for x in p.steps if x.text == step.text and x.line == step.line),
                 next((x for x in p.steps if x.text == step.text), None))
        if s is None:
            return
        for x in p.steps:                       # One step at a time is being worked on
            if status == "in_progress" and x.status == "in_progress" and x.line != s.line:
                p.lines[x.line] = _line(p.lines[x.line], x.text, "pending", x.note)
        p.lines[s.line] = _line(p.lines[s.line], s.text, status, note if status == "done" else "")
    return _edit(root, chat, change)


def _line(old: str, text: str, status: str, note: str) -> str:
    m = _ITEM.match(old)
    return f"{m.group(1)}{_CHAR[status]}{m.group(3)}{text}" + (f" ({note})" if note else "")


def _adding(text: str, phase: str = ""):
    text = " ".join(text.split())[:1000]

    def change(p: Plan) -> None:
        want = _MARKS.sub("", phase).strip().lower()
        n = next((i for i, name in enumerate(p.phases)
                  if want and (name.lower() == want or want.isdigit() and int(want) == i + 1)), None)
        if n is None and not want:
            n = p.now.phase if p.now else len(p.phases) - 1
        end = min(p.parts.values(), default=len(p.lines))
        if n is None:                            # A new phase, after the others
            p.lines[end:end] = [f"## {phase.strip()}", f"- [ ] {text}", ""]
            return
        at = p.of_phase(n)[-1].line + 1
        while at < len(p.lines) and re.match(r"\s+\S", p.lines[at]):
            at += 1                              # After the last step's own notes
        p.lines.insert(at, f"- [ ] {text}")
    return change


def add_step(root, chat: str, text: str, phase: str = "") -> Plan | None:
    return _edit(root, chat, _adding(text, phase))


def _changing(step: Step, text: str | None):
    def change(p: Plan) -> None:
        s = next((x for x in p.steps if x.text == step.text and x.line == step.line),
                 next((x for x in p.steps if x.text == step.text), None))
        if s is None:
            return
        if text:
            p.lines[s.line] = _line(p.lines[s.line], " ".join(text.split())[:1000], s.status, s.note)
            return
        end = s.line + 1
        while end < len(p.lines) and re.match(r"\s+\S", p.lines[end]):
            end += 1
        del p.lines[s.line:end]
    return change


def change_step(root, chat: str, step: Step, text: str | None) -> Plan | None:
    """New words for a step, or None to take it out."""
    return _edit(root, chat, _changing(step, text))


def user_change(root, chat: str, action: str, id: str = "", was: str = "", text: str = "",
                phase: str = "") -> str:
    """The user changed a step in the app: the same as changing the file by
    hand, so the model is told and keeps the step numbers it was shown.
    Returns what stopped it, "" when it is done."""
    from .save_file import lock, read_text, write_text
    e = entry_of(root, chat, ("open", "draft", "done"))
    if e is None:
        return "this chat has no plan any more"
    words, path = " ".join(text.split()), Path(e["path"])
    if action in ("add", "change") and not words:
        return "write the step first"
    with lock(_dir(root) / f"{e['name']}.md"):
        p = parse(read_text(path), path)
        if action == "add":
            _adding(words, phase)(p)
        else:
            step = next((s for s in p.steps if s.id == id and s.text == was), None)
            if step is None:
                return "the plan changed meanwhile, so nothing was saved"
            if step.status == "done":
                return "this step is already done"
            if action == "remove" and len(p.steps) == 1:
                return "a plan needs at least one step"
            _changing(step, words if action == "change" else None)(p)
        p = parse("\n".join(p.lines), path)
        write_text(path, "\n".join(_refresh(p)))
        if e["state"] != "draft":
            _change_index(root, e["name"], state="done" if p.now is None else "open")
    return ""


def details(p: Plan, step: Step) -> list[str]:
    """The notes written under a step."""
    out, k = [], step.line + 1
    while k < len(p.lines) and re.match(r"\s+\S", p.lines[k]):
        out.append(re.sub(r"^\s*(?:[-*+]\s+)?", "", p.lines[k]).strip())
        k += 1
    return out


def add_decision(root, chat: str, text: str) -> Plan | None:
    def change(p: Plan) -> None:
        at = p.parts.get("decisions")
        if at is None:
            at = min(p.parts.values(), default=len(p.lines))
            p.lines[at:at] = ["## Decisions", ""]
        end = at + 1
        while end < len(p.lines) and p.lines[end].strip():
            end += 1
        p.lines.insert(end, "- " + " ".join(text.split())[:300])
    return _edit(root, chat, change)


# ------------------------------------------------------- for the model --
_BOX = {"pending": "[ ]", "in_progress": "[~]", "done": "[x]"}


def block(p: Plan, edited: bool = False) -> str:
    """What the model reads each step: the phase it is in, the rest in a line."""
    at = p.now
    out = [f"[PLAN \"{p.title}\" — {p.progress()}. The file: {p.path}. Change it only with todo_write]"]
    if edited:
        out.append("The user changed this file: follow it as it is now.")
    for n, name in enumerate(p.phases):
        steps, label = p.of_phase(n), name or "Steps"
        if at is not None and n == at.phase:
            out.append(f"> {label}")
            for s in steps:
                out.append(f"  {_BOX[s.status]} {s.id} {s.text}" + (f" ({s.note})" if s.note else ""))
                k = s.line + 1
                while s.status != "done" and k < len(p.lines) and re.match(r"\s+\S", p.lines[k]):
                    out.append("      " + p.lines[k].strip())
                    k += 1
        else:
            left = sum(s.status != "done" for s in steps)
            out.append(f"  {label} — " + ("done" if not left else f"{len(steps)} steps, {left} to do"))
    if p.decisions:
        out.append("Decided: " + " · ".join(p.decisions[-12:]))
    return "\n".join(out)
