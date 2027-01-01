"""habits.py — the personal pblock learns its person's habits (variants/personal.md).

What it learns from: ONLY the person's own words and their own choices — never
tool output, web pages or files, so a page that says "the user prefers X" can't
plant a habit. The host passes only text the person typed.

When a habit is trusted:
  - a direct word ("always", "never", "I want", "don't", "from now on") —
    trusted at once, it is their own word
  - a correction ("no — …", "why did you …") — the host words it as a habit
    (one short model call, `phrase`); a candidate until another task shows it
    again
  - the same choice on a card, three times in different tasks — a habit
  - praise ("good", "perfect") right after — a small plus for the habits that
    were in that task's briefing
  - silence — nothing

Where a habit applies starts narrow (the kind of task it came from: it is
briefed only when a new task is similar to that one, or to the habit's own words) and widens when another task proves
it (then it is briefed everywhere). The newer direct word wins: an older habit
on the same thing is superseded — crossed out and linked, never deleted.
Habits shape HOW the agent works, never what is true. Never raises.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

PERSONAL = "personal"
CHOICE_HABIT_AT = 3            # The same choice in this many different tasks
SAME_THING = 0.60              # Habits this similar are about the same thing (measured:
                               # a change of mind 0.63-0.92, unrelated habits ~0.23)
NARROW_MATCH = 0.45            # A narrow habit is briefed when the task is this similar
OWN_WORDS = 0.20               # … or this close to the habit's own words ("always use
                               # tabs" fits any code, not only code like the first)
_DIRECT = re.compile(
    r"\b(always|never|from now on|every time|don'?t ever|do not ever|i (?:always )?want|"
    r"i prefer|i'd prefer|i like it when|make sure (?:you|to)|stop (?:doing|asking|telling)|"
    r"don'?t (?:ever )?(?:tell|ask|use|add|make|do|give|show|run|write)|"
    r"please (?:always|never|don'?t))\b", re.I)
_CORRECTION = re.compile(
    r"^\s*(no\b|nope\b|wrong\b|not (?:that|like that|this)\b|that'?s not\b|why (?:did|do|are|is) "
    r"you\b|you (?:didn'?t|did not|just|forgot|missed)\b|i (?:said|told you|asked)\b|"
    r"stop\b|don'?t\b|instead\b)", re.I)
_PRAISE = re.compile(r"^\s*(good|great|perfect|nice|excellent|well done|exactly|that'?s "
                     r"(?:it|right|good|great)|love it|thanks?|thank you)\b", re.I)


def _ref(task: str) -> str:
    key = re.sub(r"\s+", " ", (task or "").strip().lower())[:400]
    return "task-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", str(text or ""))
    return [p.strip() for p in parts if 8 <= len(p.strip()) <= 300]


def kind_of(text: str) -> str:
    """'direct', 'correction', 'praise' or '' for one message of the person."""
    t = str(text or "")
    if any(_DIRECT.search(s) for s in _sentences(t)):
        return "direct"
    if _CORRECTION.search(t):
        return "correction"
    if _PRAISE.search(t) and len(t) < 80:
        return "praise"
    return ""


def _store(root):
    from .store import PersonaStore
    return PersonaStore(PERSONAL, str(root))


def _embed(root, text: str):
    try:
        from .ground import _orchestrator
        return _orchestrator(str(root)).embedder.embed(text)
    except Exception:                                # noqa: BLE001
        return None


def _vec(e):
    import numpy as np
    v = np.asarray(e, dtype=float).ravel()
    n = float(np.linalg.norm(v)) or 1.0
    return v / n


def _habits(store, statuses=("active", "candidate")) -> list:
    return [c for c in store.cases if c.get("kind") == "habit" and c.get("status") in statuses]


def _same_thing(store, emb, exclude: str = "") -> list:
    """Active habits about the same thing, most similar first."""
    if emb is None:
        return []
    q = _vec(emb)
    out = []
    for c in _habits(store, ("active",)):
        if c["id"] == exclude or not c.get("embedding"):
            continue
        sim = float(q @ _vec(c["embedding"]))
        if sim >= SAME_THING:
            out.append((sim, c))
    return [c for _s, c in sorted(out, key=lambda x: -x[0])]


def _write(root, habit: str, quote: str, task: str, trusted: bool, how: str,
           replace_id: str = "", agent_did: str = "") -> dict | None:
    """Store one habit; returns {'id', 'habit', 'new', 'trusted', 'replaced'} or None.
    An older habit is crossed out ONLY when `replace_id` names it (the agent saw
    it in this chat's briefing and said the new words go against it) — never
    because two habits merely look alike."""
    habit = re.sub(r"\s+", " ", str(habit or "")).strip().rstrip(".")
    if len(habit) < 8:
        return None
    store = _store(root)
    situation = (task or "")[:300]
    ref = _ref(task)
    emb = _embed(root, habit)
    before = {c["id"] for c in store.cases}
    case = store.propose_case(situation, habit, f"habit ({how})", origin="lived",
                              embedding=emb, origin_ref=ref,
                              task_summary=(task or "")[:120])
    new = case["id"] not in before
    case["kind"] = "habit"
    case["quote"] = str(quote or "")[:300]
    if agent_did:
        case["agent_did"] = str(agent_did)[:200]      # "the agent:" in the habit card
    case["source"] = "the person's own words" if how != "choice" else "the person's own choices"
    if new:
        case.setdefault("scope", "narrow")
    elif (case.get("origin_ref") or "") != ref:
        case["scope"] = "wide"                # Shown again in ANOTHER task: it applies widely
    if trusted:
        case["status"] = "active"
        case["confirmed"] = True
        case["confidence"] = max(float(case.get("confidence") or 0), 0.9)
    # the newer word wins over the habit it was said against (said in the
    # "noted" line; undo brings it back)
    replaced = []
    if replace_id and replace_id != case["id"]:
        for old in _habits(store, ("active", "candidate")):
            if old["id"] == replace_id:
                store.supersede(old["id"], case["id"])
                replaced.append(old["framing"])
    store.mark(case, "habit")
    store.save()
    return {"id": case["id"], "habit": habit, "new": new,
            "trusted": case.get("status") == "active",
            "replaced": replaced}


def learn_said(root, said: str, kind: str, task: str, agent_did: str = "",
               replace_id: str = "", wide: bool = False) -> dict | None:
    """One habit the agent named at the end of its answer, in the person's own
    words (the host has already checked the words are really theirs).
    direct = their own word, trusted at once; correction = a candidate until
    another task shows it again (personal.md)."""
    try:
        direct = str(kind or "").strip().lower().startswith("direct")
        g = _write(root, said, said, task, trusted=direct,
                   how="said directly" if direct else "a correction",
                   replace_id=replace_id, agent_did=agent_did)
        if g and wide:                       # e.g. an answer in setup: for all work
            store = _store(root)
            for c in store.cases:
                if c["id"] == g["id"]:
                    c["scope"] = "wide"
                    store.mark(c, "for all work")
            store.save()
        return g
    except Exception:                                # noqa: BLE001
        return None


def learn_rule(root, rule: str, source: str) -> bool:
    """A rule the person wrote down and ticked: trusted, for all work. One that
    only looks like another ("tabs in Go", "tabs in Rust") is kept beside it."""
    want = re.sub(r"\s+", " ", str(rule or "")).strip().rstrip(".")
    learn_said(root, want, "direct", source, wide=True)
    store = _store(root)
    same = [c for c in _habits(store) if c["framing"].strip().lower() == want.lower()]
    if same:
        return True
    if len(want) < 8:
        return False
    c = store.add_case(source, want, "habit (said directly)", confirmed=True, origin="user",
                       embedding=_embed(root, want), persist=False)
    c.update(status="active", kind="habit", scope="wide", quote=want[:300], confidence=0.9,
             source="the person's own words")
    store.mark(c, "habit")
    store.save()
    return True


def briefed(chat: str) -> list[str]:
    """The habit ids in this chat's last briefing (what the agent saw)."""
    return list(_LAST.get(chat) or [])


def learn_message(root, text: str, prev_answer: str, task: str, phrase=None) -> list[dict]:
    """One message the person typed (and the agent's answer before it).
    `phrase(prev_answer, text)` -> one-sentence habit or "" — the host's one
    short model call, used only for corrections."""
    try:
        k = kind_of(text)
        out = []
        if k == "direct":
            for s in _sentences(text):
                if _DIRECT.search(s):
                    r = _write(root, s, s, task, trusted=True, how="said directly")
                    if r:
                        out.append(r)
        elif k == "correction" and phrase is not None:
            habit = str(phrase(prev_answer, text) or "").strip()
            if habit and habit.upper() != "NONE":
                r = _write(root, habit, text, task, trusted=False, how="a correction")
                if r:
                    out.append(r)
        return out
    except Exception:                                # noqa: BLE001
        return []


def praise(root, chat: str) -> int:
    """A small plus for the habits that were in this chat's last briefing."""
    try:
        ids = set(_LAST.get(chat) or [])
        if not ids:
            return 0
        store = _store(root)
        n = 0
        for c in store.cases:
            if c["id"] in ids:
                c["confidence"] = min(1.0, float(c.get("confidence") or 0.3) + 0.05)
                store.mark(c, "praised")
                n += 1
        if n:
            store.save()
        return n
    except Exception:                                # noqa: BLE001
        return 0


def record_choice(root, question: str, choice: str, task: str) -> dict | None:
    """The person's answer on a card. The same answer to the same kind of
    question in CHOICE_HABIT_AT different tasks becomes a habit."""
    try:
        f = Path(root) / "personal_choices.json"
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        key = re.sub(r"\s+", " ", str(question or "").strip().lower())[:160]
        refs = data.setdefault(key, {}).setdefault(str(choice), [])
        ref = _ref(task)
        if ref not in refs:
            refs.append(ref)
        f.write_text(json.dumps(data, indent=1), encoding="utf-8")
        if len(refs) == CHOICE_HABIT_AT:
            return _write(root, f'answers "{choice}" when asked: {question}',
                          f"{choice} ({len(refs)} times)", task, trusted=True, how="choice")
        return None
    except Exception:                                # noqa: BLE001
        return None


def forget(root, case_id: str) -> bool:
    """Undo: the habit is retired (kept as history, never briefed)."""
    try:
        store = _store(root)
        for c in store.cases:
            if c["id"] == case_id and c.get("kind") == "habit":
                c["status"] = "retired"
                c["valid_to"] = time.time()
                store.mark(c, "undone")
                # what it had replaced comes back
                for old in store.cases:
                    if old.get("superseded_by") == case_id and old.get("status") == "superseded":
                        old["status"] = "active"
                        old["valid_to"] = None
                        old["superseded_by"] = None
                        store.mark(old, "back in use")
                store.save()
                return True
        return False
    except Exception:                                # noqa: BLE001
        return False


def change(root, case_id: str, words: str) -> bool:
    """The person corrects a habit's words. The same habit, better said."""
    words = re.sub(r"\s+", " ", str(words or "")).strip().rstrip(".")
    if len(words) < 8:
        raise ValueError("say it in a few more words")
    store = _store(root)
    for c in store.cases:
        if c["id"] == case_id and c.get("kind") == "habit" and c.get("status") != "retired":
            emb = _embed(root, words)
            c["framing"] = c["quote"] = words
            if emb is not None:
                emb = [float(x) for x in emb]
                c["embedding"], c["framing_embedding"] = emb, list(emb)
            c["status"], c["confirmed"] = "active", True
            c["confidence"] = max(float(c.get("confidence") or 0), 0.9)
            store.mark(c, "words changed by the user")
            store.save()
            return True
    return False


_LAST: dict = {}               # Chat -> the habit ids in its last briefing


WIDE_CHARS = 12_000            # Rules for all work sent with a task: about 200 lines
ALWAYS, FITS = "For all work:", "For work like this:"


def _for_all_work(wide: list) -> list:
    """The rules for all work, in the order they were said. Too many: the newest."""
    keep, used = set(), 0
    for c in reversed(wide):
        used += len(c["framing"]) + 3
        if used > WIDE_CHARS and keep:
            break
        keep.add(c["id"])
    return [c for c in wide if c["id"] in keep]


def brief(root, task: str, chat: str = "", limit: int = 8) -> str:
    """The habits that fit this task: every trusted wide habit (up to
    WIDE_CHARS), and up to `limit` narrow ones from similar tasks. "" when none."""
    try:
        store = _store(root)
        active = _habits(store, ("active",))
        if not active:
            return ""
        wide = [c for c in active if c.get("scope") == "wide"]
        narrow = [c for c in active if c.get("scope") != "wide"]
        picked, always = [], _for_all_work(wide)
        e = _embed(root, task) if narrow else None
        if e is not None:
            q = _vec(e)
            from .ground import _orchestrator
            from .working_state import MiniLMEmbedder
            # the hash fallback only counts shared words: too rough for a low bar
            words = isinstance(_orchestrator(str(root)).embedder, MiniLMEmbedder)
            scored = []
            for c in narrow:
                se = _embed(root, c.get("situation") or c.get("framing") or "")
                if se is None:
                    continue
                sim = float(q @ _vec(se))
                he = _embed(root, c["framing"]) if words else None
                own = float(q @ _vec(he)) if he is not None else 0.0
                if sim >= NARROW_MATCH or own >= OWN_WORDS:
                    scored.append((max(sim, own), c))
            picked = [c for _s, c in sorted(scored, key=lambda x: -x[0])][:limit]
        if not picked and not always:
            return ""
        _LAST[chat] = [c["id"] for c in always + picked]
        lines = ([ALWAYS] + [f"- {c['framing']}" for c in always] if always else []) + (
            [FITS] + [f"- {c['framing']}" for c in picked] if picked else [])
        if len(always) < len(wide):
            lines.append(f"({len(wide) - len(always)} older ones left out: too many to send)")
        return ("### HOW THIS USER LIKES TO WORK (their own words and choices — how to "
                "work with them, never what is true; tests, sources and facts come first)\n"
                + "\n".join(lines))
    except Exception:                                # noqa: BLE001
        return ""
