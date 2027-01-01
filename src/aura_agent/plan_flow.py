"""plan_flow.py — plan mode from the first look to the finished work.

In plan mode Aura looks around freely and changes nothing. Its answer ends in
numbered steps. The user then starts the work ("go", or the Start building
button), keeps planning, or says what to change.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

PLAN_NOTE = (
    "[PLAN MODE] The user wants a plan first. Read, search and run looking commands as much "
    "as you need; don't write files or change anything. Ask with clarify only what you can't "
    "find out yourself. End with the plan: a heading '# <short name of the work>', a heading "
    "'## Plan', then numbered steps, one line each, concrete enough to carry out (which files, "
    "what changes, how it is checked). Work with more than about eight steps goes in phases, each "
    "something that can be tried by itself: '### Phase 1: <name>' with its steps under it. The plan "
    "becomes a checklist file the user can change; they start the work with one click or word, so "
    "don't tell them to change a mode.")
GO_NOTE = (
    "[PLAN ACCEPTED] The user said yes: every tool is available again. Carry out the whole "
    "plan now, step by step, phase by phase, until it is finished and checked. The plan is a file, "
    "shown to you at every step: set a step in_progress when you start it and done when it is finished "
    "(todo_write); do and check the work of a step before you tick it. When the user decides something "
    "that shapes the work, note it (action=decision). "
    "Steps that don't need each other can go to helpers (delegate) at the same time.")

_GO = re.compile(
    r"^\s*(?:(?:ok(?:ay)?|yes|yeah|yep|sure|great|good|perfect|cool|fine|alright|please|now|so|"
    r"let'?s|just|you can|can you)[\s,.!]+)*"
    r"(?:go|start(?:ed)?|begin|build|do|make|proceed|implement|execute|carry|continue)"
    r"(?:[\s,]+(?:go|ahead|on|with|and|start|build|do|make|implement|execute|it|this|that|all|"
    r"everything|the|plan|work|out|making|building|working|coding|implementing|doing|now|then|"
    r"please|again))*[\s.!]*$", re.I)
_YES = re.compile(r"^\s*(?:ok(?:ay)?|yes|yeah|yep|sure|approved?|accept(?:ed)?|looks good|perfect|"
                  r"great|lgtm)[\s.!]*$", re.I)
_NOT_YET = re.compile(r"\b(don'?t|do not|not|wait|but|instead|except|change|research|why|"
                      r"what|how|when|which|first|before|only|without)\b|\?", re.I)
_STEP = re.compile(r"^\s{0,3}(?:#+\s*)?(?:\*\*)?(?:step\s+)?(\d{1,3})[.):]\s*(?:\*\*)?\s*(.+)$", re.I)
_BOX = re.compile(r"^\s{0,3}[-*+]\s+\[[ xX~]?\]\s+(.+)$")
_SUB = re.compile(r"^(?:\s{2,}|\t)\s*(?:[-*+]|\d{1,3}[.)])\s+(?:\[[ xX~]?\]\s+)?(.+)$")
_BULLET = re.compile(r"^[-*+]\s+(.+)$")
_HEAD = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*$")
_BOLD = re.compile(r"^\s*\*\*([^*]+)\*\*:?\s*$")
_PHASE = re.compile(r"^(?:phase|stage|part|milestone)\s+(?:\d+|[ivx]+|one|two|three|four|five)\b", re.I)
_PLAN = re.compile(r"^(?:the\s+)?(?:\w+\s+)?plan\b.{0,60}$", re.I)


@dataclass
class Outline:
    title: str
    phases: list                 # [(name, [(step, [its notes])])]

    @property
    def steps(self) -> list[str]:
        return [t for _n, steps in self.phases for t, _s in steps]


def _clean(text: str) -> str:
    return re.sub(r"[*`]{1,3}|(?<!\w)_{1,3}|_{1,3}(?!\w)", "", text).strip(" :")[:300]


def outline(answer: str) -> Outline | None:
    """The plan in an answer: its phases with their steps. None = no plan."""
    lines, code, title = [], False, ""
    for ln in str(answer or "").replace("\r\n", "\n").split("\n"):
        if ln.lstrip().startswith("```"):
            code = not code
        elif not code:
            lines.append(ln)
    begin, size = None, 7
    for i, ln in enumerate(lines):
        h, b = _HEAD.match(ln), _BOLD.match(ln)
        words = _clean(h.group(2) if h else b.group(1) if b else ln if re.match(r"\s*(the\s+)?plan:?\s*$", ln, re.I) else "")
        if h and len(h.group(1)) == 1 and not title and not re.fullmatch(r"(the\s+)?plan", words, re.I):
            title = words
        if words and _PLAN.match(words) and not _PHASE.match(words):
            begin, size = i + 1, len(h.group(1)) if h else 7
    if begin is not None:
        got = _phases(lines[begin:], size)
        if got:
            return Outline(title, got)
    first = next((i for i, ln in enumerate(lines)
                  if (h := _HEAD.match(ln) or _BOLD.match(ln)) and _PHASE.match(_clean(h.group(h.lastindex)))), None)
    if first is not None:
        got = _phases(lines[first:], 1)
        if got:
            return Outline(title, got)
    best: list = []
    for part in _lists(lines):
        best = part if len(part) > len(best) else best
    return Outline(title, [("", best)]) if len(best) >= 2 else None


def _deep(ln: str) -> int:
    return len(ln.expandtabs(4)) - len(ln.expandtabs(4).lstrip())


def _lists(lines: list[str]) -> list[list]:
    out: list[list] = [[]]
    base = 0
    for ln in lines:
        m = _STEP.match(ln)
        if m and out[-1] and _deep(ln) >= base + 2:
            m = None                             # A step of the step above
        elif m and int(m.group(1)) == 1:
            base = _deep(ln)
        if m:
            if int(m.group(1)) == 1:
                out.append([])
            if _clean(m.group(2)):
                out[-1].append((_clean(m.group(2)), []))
        elif out[-1] and (s := _SUB.match(ln)) and _clean(s.group(1)):
            out[-1][-1][1].append(_clean(s.group(1)))
    return out


def _phases(lines: list[str], size: int) -> list:
    """Headings with steps under them."""
    out: list = []
    name, steps, base = "", [], 0

    def keep() -> None:
        if steps:
            out.append((name, list(steps)))
    for ln in lines:
        h, b = _HEAD.match(ln), _BOLD.match(ln)
        words = _clean(h.group(2) if h else b.group(1) if b else ln if _PHASE.match(ln.strip()) else "")
        numbered = _STEP.match(ln)
        if numbered and steps and _deep(ln) >= base + 2:
            numbered = None                      # A step of the step above
        if words and not (numbered and not (h and _PHASE.match(words))):
            if h and len(h.group(1)) <= size and not _PHASE.match(words):
                if out or steps:
                    break
                continue
            keep()
            name, steps = words, []
            continue
        m = numbered or (None if steps and _deep(ln) >= base + 2 else _BOX.match(ln))
        if m:
            text = _clean(m.group(m.lastindex))
            base = base if steps else _deep(ln)
            if text:
                steps.append((text, []))
        elif steps and (s := _SUB.match(ln)):
            if _clean(s.group(1)):
                steps[-1][1].append(_clean(s.group(1)))
        elif _PHASE.match(name) and (s := _BULLET.match(ln)) and _clean(s.group(1)):
            steps.append((_clean(s.group(1)), []))
    keep()
    # "1.
    if len(out) == 1 and all(_PHASE.match(t) and subs for t, subs in out[0][1]):
        out = [(t, [(s, []) for s in subs]) for t, subs in out[0][1]]
    return out


def steps(answer: str) -> list[str]:
    """."""
    o = outline(answer)
    return o.steps if o else []


def draft(root, chat: str, answer: str, goal: str = ""):
    """Plan mode ended with a plan: its file, for the user to read and change
    before the work starts. None when the answer holds no plan."""
    from . import plan_file as PF
    o = outline(answer)
    if o is None or not chat:
        return None
    words = " ".join(str(goal or "").split())
    return PF.create(root, chat, o.title or words[:60] or "Plan", o.phases, state="draft")


def says_go(message: str, last_answer: str) -> bool:
    """In plan mode: does this message start the work?"""
    t = str(message or "").strip()
    if not t or not str(last_answer or "").strip() or len(t.split()) > 8 or _NOT_YET.search(t):
        return False
    return bool(_GO.match(t)) or bool(_YES.match(t) and steps(last_answer))


def checklist(root, chat: str, answer: str, goal: str = "") -> int:
    """The user said start: the draft, as they left it, becomes this chat's plan.
    How many steps.
    """
    from . import plan_file as PF
    p = PF.start(root, chat)
    if p is None:
        o = outline(answer)
        p = PF.create(root, chat, o.title or " ".join(goal.split())[:60], o.phases) if o else None
    return len(p.steps) if p else 0
