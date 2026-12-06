"""cheatsheet.py — what is true NOW, one list shared by every chat.

The checker's reference (plans/MEMORY-REBUILD-BUILD-PLAN.md, Part F). Habits
("how I like to work") are the personal Persona's, not this list's.

  1. a current state, plan or commitment — not an event, question or chit-chat;
  2. a later answer or action would be different if it were missing or old;
  3. it comes from the person's own words (checked here).

Who decides what is newest: THIS CODE, never the model. Every line carries the
time of the message it came from (copied from the saved message, not written by
the model). The newest time wins; inside one chat the higher message number
breaks a tie. A message indexed late that is older than the current value goes
straight to history. The model is shown plain words — NOW / OLD, replaced
<date> — sorted by code.

Stored as an append-only event file in Aura's home (one per person); a "forget"
rewrites it so the forgotten value is gone from the list, its history and every
line that mentions it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

DIMS = ("when", "where", "who", "thing", "goal")
_WORD = re.compile(r"[a-z0-9][a-z0-9.\-']*")
_STOP = set("""a an the and or but if then to of in on at for with from by is are was were be
been it its this that these those i you we they he she me my our your us them as so do does
did not no yes can could would should will just also into out up down over than there here what
which who how why when where all any some more most other such only own same too very now
lives live living uses use using has have had user user's""".split())


def path() -> Path:
    from .paths import aura_home
    return aura_home() / "memory" / "cheatsheet.jsonl"


def _read() -> list[dict]:
    out = []
    try:
        with open(path(), encoding="utf-8", errors="replace") as f:
            for ln in f:
                ln = ln.strip()
                if ln:
                    try:
                        out.append(json.loads(ln))
                    except json.JSONDecodeError:
                        continue
    except OSError:
        pass
    return out


def _append(ev: dict) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")


def _norm(s: str) -> str:
    return " ".join(str(s or "").lower().replace("’", "'").split()).strip(" .!?,;:\"'")


def subject_key(subject: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", _norm(subject)).strip("_")[:60]


def _fp(text: str) -> str:
    """A fingerprint of a value: tells "the same value again" without keeping
    the words (the list keeps only what is true now)."""
    return hashlib.sha1(_norm(text).encode("utf-8")).hexdigest()[:12]


def _order(ev: dict) -> tuple:
    """Newest = latest message time; a tie inside one chat: the higher number."""
    return (float(ev.get("ts") or 0), int(ev.get("seq") or 0))


# ------------------------------------------------------------------ write --
def record(op: str, subject: str, value: str, *, ts: float, chat: str, seq: int,
           said: str = "", dim: str = "thing", many: bool = False,
           until: str = "") -> dict | None:
    """One change from the index call — the MODEL's word decides, code never
    guesses (a guess once marked a second, separate thing as replacing the
    first): add (also true now — nothing becomes OLD), change, close, unclear
    (the current value can't be told any more). The stamp (ts, chat, seq) is
    the saved message's.
    """
    op = str(op or "").lower().strip()
    if op in ("replace", "update"):
        op = "change"                    # Same effect: the whole value, newest wins
    if op not in ("add", "change", "close", "unclear"):
        return None
    key = subject_key(subject)
    if not key or (op in ("add", "change") and not _norm(value)):
        return None
    # something the person asked to forget never comes back from an older
    # message indexed later (a newer telling, after the forget, may)
    from .chat_parts import hide_pattern            # The same matching as the hiding
    for w, fts in _hidden_with_ts():
        pat = hide_pattern([w]) if float(ts or 0) <= fts else None
        if pat is not None and (pat.search(str(value or "")) or pat.search(str(subject or ""))):
            return None
    # a value this subject already had and lost (replaced or ended) comes back
    # only as UNCLEAR: a quote, a paste or a passing mention must not quietly
    # make it current again; the chat itself still has the newest words
    if op in ("add", "change"):
        s = state().get(key)
        was = s and (any(_norm(o.get("value")) == _norm(value) for o in s["old"])
                     or any(g.get("h") == _fp(value) for g in s["gone"]))
        if was and not any(_norm(n.get("value")) == _norm(value) for n in s["now"]):
            newest = max((_order(e) for e in s["now"] + s["old"] + s["gone"]
                          + [x for x in (s.get("closed"),) if x]), default=(0, 0))
            if (float(ts or 0), int(seq or 0)) > newest:
                op, value = "unclear", "said again: " + " ".join(str(value).split())[:200]
    ev = {"op": op, "v": 2, "subject": key, "label": " ".join(str(subject).split())[:60],
          "value": " ".join(str(value or "").split())[:240],
          "dim": dim if dim in DIMS else "thing", "many": bool(many),
          "ts": round(float(ts or 0), 3), "chat": str(chat or ""), "seq": int(seq or 0),
          "said": " ".join(str(said or "").split())[:240], "at": round(time.time(), 3)}
    u = _until_ts(until)
    if u:
        ev["until"] = u
    _append(ev)
    _compact()
    return ev


def _has_phrase(hay: str, phrase: str) -> bool:
    """`phrase` as whole words in `hay` (both already _norm'd)."""
    if not phrase:
        return False
    return re.search(r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])", hay) is not None


def _names_in(value: str) -> list[str]:
    """Names and numbers in a value: capitalised words that are not the first
    word of a sentence (so "Drives a Honda" gives Honda, not Drives), and
    words with digits."""
    out = []
    for m in re.finditer(r"[A-Za-z0-9][\w\-']{2,}", str(value or "")):
        w = m.group(0)
        before = value[:m.start()].rstrip()
        first = not before or before[-1] in ".!?:;—-"
        if w.lower() in _STOP:
            continue
        namey = w.endswith("'s") or (len(w) > 1 and w.isupper())   # Levi's, IBM: names even first
        if any(c.isdigit() for c in w) or (w[0].isupper() and (not first or namey)):
            out.append(w[:-2] if w.endswith("'s") else w)
    return out


def mark_read(ts: float) -> None:
    """The index has read the chat up to this message time (for the header:
    "what was true as of <date>")."""
    if not ts:
        return
    have = max((float(e.get("ts") or 0) for e in _read() if e.get("op") == "upto"), default=0.0)
    if float(ts) > have:
        _append({"op": "upto", "subject": "", "ts": round(float(ts), 3)})
        _compact()


def _until_ts(until: str) -> float:
    """."""
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", str(until or ""))
    if not m:
        return 0.0
    try:
        return time.mktime((int(m.group(1)), int(m.group(2)), int(m.group(3)), 23, 59, 59, 0, 0, -1))
    except (OverflowError, ValueError):
        return 0.0


def _compact() -> None:
    """Only what is true NOW stays in the file. Kept: the current lines, UNCLEAR /
    NO LONGER states, and value-free markers so a chat indexed late can't bring
    an old value back.
    """
    evs = _read()
    st = _replay(evs)
    keep = [e for e in evs if e.get("op") == "forget"]
    upto = max((float(e.get("ts") or 0) for e in evs if e.get("op") == "upto"), default=0.0)
    if upto:
        keep.append({"op": "upto", "subject": "", "ts": upto})
    for key, s in st.items():
        b = s["barrier"]
        if b is not None and not any(n is b for n in s["now"]):
            if s["closed"] is b:
                # it ended: NO LONGER stays (without the old value)
                keep.append({**b, "value": "", "said": ""})
            else:
                # the value it ended is gone; only "older is not current" stays
                keep.append({"op": "mark", "subject": key, "label": b.get("label", key),
                             "ts": b.get("ts"), "seq": b.get("seq"), "chat": b.get("chat", "")})
        keep += s["gone"]
        for o in s["old"]:
            ended = o.get("closed_ts")
            if ended is None:
                later = [n for n in s["now"] + s["old"] if _order(n) > _order(o)]
                ended = min((n["ts"] for n in later), default=o.get("ts"))
            keep.append({"op": "gone", "subject": key, "label": s["label"],
                         "h": _fp(o.get("value", "")),
                         "nh": [_fp(n) for n in _names_in(o.get("value", ""))],
                         "said_ts": o.get("ts"), "ts": ended})
        keep += s["now"]
        keep += [p for p in s["partial"] if b is None or _order(p) > _order(b)]
        if s["unclear"] is not None:
            keep.append(s["unclear"])
    if [json.dumps(e, sort_keys=True) for e in keep] == \
            [json.dumps(e, sort_keys=True) for e in evs]:
        return                            # Nothing to rewrite
    p = path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in keep),
                   encoding="utf-8")
    os.replace(tmp, p)


def forget(subject_or_words: str, *, ts: float, chat: str = "", seq: int = 0,
           hide_also: list[str] | None = None, topic: str = "") -> int:
    """The person asked to forget something: every event whose subject or value
    matches is removed from the file (list AND history); a marker with the
    subject only (never the value) stays so later lines are not re-added from
    an older message. `hide_also`: the person's own words for the thing (from
    the answer's forget line), hidden in everything the model sees.
    """
    want = _norm(subject_or_words)
    key = subject_key(subject_or_words)
    # too short or only small words: nothing is wiped by words (it could hit
    # anything) — only an exact subject; the hide words still apply
    by_words = len(want) >= 3 and bool(_words(want))
    if not by_words and not hide_also:
        return 0
    evs = _read()
    keep, gone, hide = [], 0, [" ".join(str(h).split()) for h in (hide_also or []) if str(h).strip()]
    for ev in evs:
        if ev.get("op") in ("forget", "upto", "mark"):
            keep.append(ev)
            continue
        # whole words only: forgetting "car" never touches "career" or "scarf"
        if ev.get("subject") == key or (by_words and _has_phrase(_norm(ev.get("value", "")), want)):
            gone += 1
            # its NAMES and numbers only (never plain words like "drives" or
            # "restaurant": the live chat is hidden with these too), kept
            # ONLY to hide them ([forgotten]) — never shown, never sent
            hide += _names_in(ev.get("value", ""))
            continue
        keep.append(ev)
    # a forgotten value leaves no fingerprint either (of what was just removed,
    # or of the words the person asked to forget)
    fps = {_fp(h) for h in hide} | {_fp(w) for w in (hide_also or [])}
    if by_words:
        fps.add(_fp(want))
    keep = [e for e in keep if not (e.get("op") == "gone" and (
        e.get("h") in fps or any(n in fps for n in e.get("nh") or [])))]
    marker = {"op": "forget", "subject": key, "ts": round(float(ts or 0), 3),
              "chat": chat, "seq": int(seq or 0), "at": round(time.time(), 3),
              "hide": list(dict.fromkeys(hide))[:40]}
    # the short topic ("partner's name") — shown in the forgotten-topics list;
    # never the value itself (a topic holding a hidden word is not kept)
    t = " ".join(str(topic or "").split())[:80]
    if t and not any(_has_phrase(_norm(t), _norm(h)) for h in marker["hide"]):
        marker["topic"] = t
    keep.append(marker)
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in keep),
                   encoding="utf-8")
    os.replace(tmp, p)
    return gone


# ------------------------------------------------------------------- read --
def state() -> dict[str, dict]:
    """{subject: {label, now: [events], closed, unclear, …}} — what is true
    now, built by code from the stored lines sorted by message time."""
    return _replay(_read())


def _replay(evs: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    forgotten: dict[str, float] = {}
    for ev in sorted(evs, key=_order):
        key = ev.get("subject") or ""
        if ev.get("op") == "forget":
            forgotten[key] = float(ev.get("ts") or 0)
            out.pop(key, None)
            continue
        if key in forgotten and float(ev.get("ts") or 0) <= forgotten[key]:
            continue                      # Older than the forget: never comes back
        if ev.get("op") == "upto" or not key:
            continue                      # Bookkeeping, not a fact
        s = out.setdefault(key, {"label": ev.get("label") or key, "dim": ev.get("dim"),
                                 "many": bool(ev.get("many")), "now": [], "old": [],
                                 "closed": None, "unclear": None, "barrier": None,
                                 "partial": [], "gone": []})
        s["label"] = ev.get("label") or s["label"]
        op = ev.get("op")
        if op == "add" and not ev.get("v") and not ev.get("many"):
            op = "change"
        same = [n for n in s["now"] if _norm(n["value"]) == _norm(ev.get("value"))]
        if op == "gone":                  # A replaced value's fingerprint (no words)
            s["gone"].append(ev)
            continue
        if op == "mark":
            s["now"] = [n for n in s["now"] if _order(n) > _order(ev)]
            s["barrier"] = ev
        elif op == "add":
            if not same:                  # Also true: nothing ends
                s["now"].append(ev)
            s["closed"] = s["unclear"] = None
        elif op == "change":
            if same and len(s["now"]) == 1:          # Said again: still true, since the first time
                s["barrier"] = same[0]
            else:
                s["old"] += [n for n in s["now"] if n not in same]
                s["now"] = same[:1] or [ev]
                s["barrier"] = s["now"][0]
            s["closed"] = s["unclear"] = None
        elif op == "close":
            named = _norm(ev.get("value"))
            hit = [n for n in s["now"] if named and named in _norm(n["value"])]
            if named and len(hit) < len(s["now"]):  # Only the one it names ends
                for n in hit:
                    s["now"].remove(n)
                    s["old"].append({**n, "closed_ts": ev.get("ts")})
                s["partial"].append(ev)             # (kept: an older copy can't come back)
            else:
                s["old"] += [{**n, "closed_ts": ev.get("ts")} for n in s["now"]]
                s["now"] = []
                s["closed"] = s["barrier"] = ev
        elif op == "unclear":
            s["unclear"] = ev
    return out


def _date(ts) -> str:
    try:
        return time.strftime("%d %b %Y", time.localtime(float(ts)))
    except (TypeError, ValueError, OverflowError):
        return "?"


def _words(text: str) -> set[str]:
    out = set()
    for w in _WORD.findall(str(text or "").lower()):
        # "home." at the end of a sentence is "home" ("3.5" keeps its dot)
        w = w.rstrip(".-'")
        if w.endswith("'s"):
            w = w[:-2]
        if w in _STOP or len(w) < 3:
            continue
        out.add(w[:-1] if len(w) > 4 and w.endswith("s") else w)
    return out


def _render(key: str, s: dict, old_max: int = 0) -> list[str]:
    """The subject's lines as the model sees them: labels made here, by code. Only
    what is true now; a dated plan whose day has passed shows as ended, by
    code.
    """
    lines = []
    label = s["label"]
    today = time.time()
    now = list(s["now"])
    u = s["unclear"]
    if u is not None:
        # ONE line: what it was, since when it may have changed, why — never
        # "NOW" for a value that may be outdated
        was = [n for n in now if _order(n) <= _order(u)
               and not (n.get("until") and float(n["until"]) < today)]
        now = [n for n in now if n not in was]
        why = " ".join(str(u.get("value") or "").split())
        parts = []
        if was:
            parts.append("was: " + "; ".join(f"{n['value']} (since {_date(n['ts'])})" for n in was))
        parts.append(f"may have changed ({why})" if why and was else
                     (f"{why}; the current value isn't known" if why else
                      "the current value isn't known"))
        lines.append(f"UNCLEAR since {_date(u['ts'])}: {label} — " + "; ".join(parts)
                     + "; ask or check before relying on it")
    for n in now:
        if n.get("until") and float(n["until"]) < today:
            lines.append(f"NO LONGER: {label}: {n['value']} (its date passed: "
                         f"{_date(n['until'])})")
        else:
            lines.append(f"NOW: {label}: {n['value']} (since {_date(n['ts'])})")
    if s["closed"] is not None and not s["now"]:
        lines.append(f"NO LONGER: {label} (ended {_date(s['closed']['ts'])})")
    for o in sorted(s["old"], key=_order, reverse=True)[:old_max]:
        when = o.get("closed_ts")
        if when is None:
            nxt = [n for n in s["now"] + s["old"] if _order(n) > _order(o)]
            when = min((n["ts"] for n in nxt), default=None)
        lines.append(f"OLD, replaced {_date(when) if when else '?'}: {label}: {o['value']} "
                     f"(said {_date(o['ts'])})")
    return lines


HEAD = ("[WHAT WAS TRUE AS OF {upto} — from the person's own words in earlier chat parts "
        "(all their chats), indexed and labelled by Aura's code: NOW is the latest known "
        "on that date, NO LONGER has ended, UNCLEAR is not known. Anything the person said "
        "after {upto} — in the messages in front of you — wins over these lines.]")


def _head(st: dict) -> str:
    """The header, with the date the sheet is known up to (code, not the model):
    the newest message the index has read. Later messages are not in it."""
    upto = max((float(e.get("ts") or 0) for e in _read() if e.get("op") == "upto"),
               default=0.0)
    for s in st.values():
        for e in s["now"] + s["old"] + [s.get("closed"), s.get("unclear")]:
            if e:
                upto = max(upto, float(e.get("ts") or 0))
    return HEAD.format(upto=_date(upto) if upto else "the last index")


def related(text: str, max_chars: int = 4000, subjects: list[str] | None = None) -> str:
    """The lines related to `text` (a task, a question + draft answer, an
    index piece): subjects or values sharing words with it, plus any subject
    named in `subjects`. "" when nothing relates."""
    st = state()
    if not st:
        return ""
    want = _words(text)
    named = {subject_key(x) for x in (subjects or [])}
    scored = []
    for key, s in st.items():
        hay = _words(s["label"] + " " + key.replace("_", " ") + " "
                     + " ".join(n["value"] for n in s["now"] + s["old"][-2:]))
        hit = len(want & hay) + (5 if key in named else 0)
        if hit:
            newest = max((_order(n) for n in s["now"] + s["old"]), default=(0, 0))
            scored.append((hit, newest, key, s))
    if not scored:
        return ""
    scored.sort(key=lambda x: (-x[0], [-v for v in x[1]]))
    head = _head(st)
    lines, used = [], len(head)
    for _h, _n, key, s in scored:
        block = _render(key, s)
        cost = sum(len(b) + 1 for b in block)
        if lines and used + cost > max_chars:
            break
        lines += block
        used += cost
    return head + "\n" + "\n".join(lines) if lines else ""


def current_list(text: str = "", max_chars: int = 40_000) -> str:
    """Every current line (NOW / UNCLEAR, no history) for the index call, so it
    can see — and close — a line that the new messages end without naming it.
    The lines sharing words with `text` come first; the rest by newest."""
    st = state()
    if not st:
        return ""
    want = _words(text)
    rows = []
    for key, s in st.items():
        if not s["now"] and s["unclear"] is None:
            continue
        hay = _words(s["label"] + " " + " ".join(n["value"] for n in s["now"]))
        newest = max((_order(n) for n in s["now"] + s["old"]), default=(0, 0))
        rows.append((len(want & hay), newest, key, s))
    rows.sort(key=lambda x: (-x[0], [-v for v in x[1]]))
    head = _head(st)
    lines, used = [], len(head)
    for _h, _n, key, s in rows:
        block = _render(key, s, old_max=0)
        cost = sum(len(b) + 1 for b in block)
        if lines and used + cost > max_chars:
            break
        lines += block
        used += cost
    return head + "\n" + "\n".join(lines) if lines else ""


def everything(max_chars: int | None = None) -> str:
    """All current lines (for "what do you know about me?" / the decisions list)."""
    st = state()
    lines = []
    for key, s in sorted(st.items(), key=lambda kv: kv[1]["label"].lower()):
        lines += _render(key, s)
    body = "\n".join(lines)
    if max_chars and len(body) > max_chars:
        body = body[:max_chars].rsplit("\n", 1)[0] + "\n… (more: ask about a subject)"
    return (_head(st) + "\n" + body) if body else ""


def changed_since(text: str, ts: float) -> str:
    """For an older message quoted to the model: if it mentions a value this
    list has since replaced or ended (after the message was said), the code-
    made label saying so — "CHANGED later: now <subject>: <value> (since <date>)". "" when nothing it mentions has changed since."""
    low = " " + " ".join(str(text or "").lower().split()) + " "
    words = _words(text)
    tokens = {_fp(t) for t in re.findall(r"[A-Za-z0-9][\w\-']{2,}", str(text or ""))}
    out = []
    for key, s in state().items():
        olds = [(o.get("ts"), _names_in(o.get("value", "")), o.get("value", "")) for o in s["old"]]
        olds += [(g.get("said_ts"), g.get("nh") or [], None) for g in s["gone"]]
        for said_ts, names, value in olds:
            if float(said_ts or 0) > float(ts or 0) + 86400:
                continue                  # Said after this message: not what it mentions
            if value is None:             # Only its fingerprint is kept: names by hash
                hit = bool(names) and all(h in tokens for h in names)
            else:
                vw = _words(value)
                hit = (all(f" {n.lower()}" in low or f"{n.lower()} " in low for n in names)
                       if names else (len(vw) >= 2 and vw <= words))
            if not hit:
                continue
            if s["now"]:
                n = max(s["now"], key=_order)
                if float(n.get("ts") or 0) > float(ts or 0):
                    out.append(f"CHANGED later: now {s['label']}: {n['value']} "
                               f"(since {_date(n['ts'])})")
            elif s["closed"] is not None and float(s["closed"].get("ts") or 0) > float(ts or 0):
                out.append(f"NO LONGER: {s['label']} (ended {_date(s['closed']['ts'])})")
            break
    return "; ".join(dict.fromkeys(out[:2]))


def forgotten_block() -> str:
    """The topics the person asked Aura to forget (topics only, never the
    values), for every call: the model must not use, repeat or hint at them.
    "" when there are none. It changes only when something new is forgotten."""
    seen, lines = set(), []
    for ev in sorted((e for e in _read() if e.get("op") == "forget" and e.get("topic")),
                     key=_order):
        t = ev["topic"]
        if t.lower() in seen:
            continue
        seen.add(t.lower())
        lines.append(f"- {t} (asked {_date(ev.get('ts'))})")
    if not lines:
        return ""
    return ("[FORGOTTEN — things the person asked Aura not to keep. Never use, repeat or hint "
            "at what they were, and don't recover them from other messages; if asked, say "
            "only that it was removed at their request.]\n" + "\n".join(lines[-40:]))


def hidden_words() -> list[str]:
    """Words of what the person asked to forget (hidden in what the model sees)."""
    return list(dict.fromkeys(w for w, _ts in _hidden_with_ts()))


def _hidden_with_ts() -> list[tuple[str, float]]:
    out: list[tuple[str, float]] = []
    for ev in _read():
        if ev.get("op") == "forget":
            out += [(w, float(ev.get("ts") or 0)) for w in ev.get("hide") or [] if len(w) > 2]
    return out


def subjects() -> list[str]:
    """The subject names already in use (the index call reuses them)."""
    return sorted({s["label"] for s in state().values()})
