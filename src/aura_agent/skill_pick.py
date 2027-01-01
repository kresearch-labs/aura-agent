"""skill_pick.py — the right skill for the work, found by itself.

The problem: over months people collect many skills. Listing them all to the
model on every turn costs tokens and doesn't help.

  - a small task gets no skill (nothing listed, nothing spent);
  - when the work is big or semi-big (testing a system, building an app,
    a plan of several steps), Aura matches the TASK STATE — the soul of the
    chat: the goal in the person's words, their latest reply, the open
    to-dos — with the skills. One that clearly fits reaches the model, in
    full, once, and one line says so. Nobody is asked: `/skills off <name>`
    stops a skill, `/<name>` uses one;
  - at most MAX_USED in one chat;
  - how each skill did is kept (the runs it was used for, and how many
    ended well): one that keeps failing is not used by itself again.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

MAX_USED = 3                   # Skills used by themselves in one chat
CLEAR_FIT = 3                  # Words of the work a skill must share to be used unasked
BIG_TODOS = 3                  # Open to-dos that make the work big
BIG_WORDS = 25                 # A request this long is big work by itself
BODY_MAX = 8000                # One skill's text sent to the model
PICKS = ".skill_picks.json"    # Per chat: the skills used
OUTCOMES = ".outcomes.json"    # Per skill: runs picked for, runs that ended well
_COMMON = {"the", "and", "for", "with", "from", "that", "this", "into", "what", "when", "how",
           "you", "your", "its", "are", "can", "all", "one", "out", "before", "after", "about",
           "please", "make", "use", "using", "get", "new", "add", "file", "files", "project",
           "code", "work", "some", "any", "not", "but", "does", "has", "have", "need", "want",
           "then", "also", "them", "they", "will", "should", "would", "could", "just", "like"}


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z][a-z0-9]{2,}", (text or "").lower())
            if w not in _COMMON]


# ---------------------------------------------------------- how big ---
def is_big(goal: str, todos: list[dict], multi: bool = False) -> bool:
    """Big or semi-big: a plan of several open steps, a task Aura already
    plans as many steps, or a long request."""
    open_ = [t for t in todos or [] if t.get("status") not in ("done", "archived")]
    return len(open_) >= BIG_TODOS or multi or len(_words(goal)) >= BIG_WORDS


def state_text(goal: str, reply: str, todos: list[dict]) -> str:
    """The soul of the chat, as words to match on."""
    items = [str(t.get("text") or t.get("title") or "") for t in todos or []
             if t.get("status") not in ("done", "archived")]
    return " ".join([goal or "", reply or "", *items])


# ---------------------------------------------------------- matching ---
def rank(text: str, skills: dict[str, dict], skip: set[str] = frozenset(),
         limit: int = 3) -> list[tuple[str, float]]:
    """Two different words in common at least, so 'the' never picks a skill."""
    from .everyday import NAMES            # Aura's everyday skills have their own way in
    docs = {n: _words(n.replace("-", " ") + " " + s.get("description", ""))
            for n, s in skills.items() if n not in skip
            and not (n in NAMES and s.get("source") == "built-in")}
    if not docs:
        return []
    q = set(_words(text))
    n = len(docs)
    avg = sum(len(d) for d in docs.values()) / n or 1
    df = {w: sum(1 for d in docs.values() if w in d) for w in q}
    out = []
    for name, d in docs.items():
        hits = q & set(d)
        if len(hits) < 2:
            continue
        score = 0.0
        for w in hits:
            tf = d.count(w)
            idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
            score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(d) / avg))
        out.append((name, round(score, 3)))
    out.sort(key=lambda x: (-x[1], x[0]))
    return out[:limit]


def look_alike(skills: dict[str, dict], name: str, description: str) -> str | None:
    """A skill of the person's that says nearly the same — asked about when
    a new one is saved (stop the pile-up before it starts)."""
    mine = set(_words(name.replace("-", " ") + " " + description))
    for other, s in skills.items():
        if other == name:
            continue
        theirs = set(_words(other.replace("-", " ") + " " + s.get("description", "")))
        both = mine & theirs
        if len(both) >= 3 and len(both) / max(1, min(len(mine), len(theirs))) >= 0.7:
            return other
    return None


# ------------------------------------------------------------ records ---
def _read(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(p: Path, d: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(d, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(p)


def chat_state(eng: Path, chat: str) -> dict:
    return _read(Path(eng) / PICKS).get(chat) or {"picked": []}


def save_chat_state(eng: Path, chat: str, st: dict) -> None:
    p = Path(eng) / PICKS
    allc = _read(p)
    allc[chat] = st
    _write(p, allc)


def _outcomes_path() -> Path:
    from .skills import _global_home
    return _global_home(None) / OUTCOMES


def outcomes() -> dict:
    return _read(_outcomes_path())


def record(names: list[str], ok: bool) -> None:
    """A run that used these skills ended (ok = no error, checks passed)."""
    if not names:
        return
    p = _outcomes_path()
    d = _read(p)
    for n in names:
        r = d.setdefault(n, {"runs": 0, "ok": 0})
        r["runs"] += 1
        r["ok"] += 1 if ok else 0
    _write(p, d)


def body_block(chosen: list[str], skills: dict[str, dict], by: str) -> str:
    parts = [f"[SKILLS FOR THIS WORK — {by}. Follow them where they fit.]"]
    for n in chosen:
        parts.append(f"--- skill {n} ---\n{str(skills[n].get('body', ''))[:BODY_MAX]}")
    return "\n".join(parts)


# ---------------------------------------------------------------- use ---
def best(eng: Path, chat: str, text: str, skills: dict[str, dict]) -> str:
    """The skill this work clearly calls for, or ''. Remembered per chat."""
    st = chat_state(eng, chat)
    used = st.get("picked") or []
    if len(used) >= MAX_USED:
        return ""
    out, want = outcomes(), set(_words(text))
    for name, _score in rank(text, skills, skip=set(used)):
        s, r = skills[name], out.get(name) or {}
        shared = want & set(_words(name.replace("-", " ") + " " + str(s.get("description", ""))))
        if len(shared) >= CLEAR_FIT and not (r.get("runs", 0) >= 3 and r.get("ok", 0) * 3 < r["runs"]):
            save_chat_state(eng, chat, {**st, "picked": [*used, name]})
            return name
    return ""
