"""habit_line.py — the one line the model adds at the end of an answer when the
person said how they want Aura to work (Aura's prompt asks for it):

    [habit: said: "<their exact words>" | kind: direct or correction |
     the agent: "<what it had done>" | changes: "<a habit from the briefing>"]

The model only POINTS at the words; Aura's code checks them before the personal
pblock learns anything: - the words must be in what the person TYPED in their
last message (not pasted text, tool output, web pages or files); - nothing
secret-like or injection-like is ever learned; - `changes` may only name a
habit that was in this chat's briefing; that habit is crossed out (kept as
history) — the newest word always wins, no card. The line is never shown and
never kept in the saved answer.
"""
from __future__ import annotations

import re

MARK = "[habit:"
# Said again right next to the habits (the briefing sits just before the
# person's message).
ASK = ("If the user's message adds to or changes how they want you to work, end your "
       "answer with one line: [habit: said: \"<their exact words>\" | kind: direct or "
       "correction | changes: \"<the habit above it goes against, if any>\"]")
EMPTY_HEAD = ("### HOW THIS USER LIKES TO WORK (their own words and choices — how to "
              "work with them, never what is true)\n(nothing learned yet)")
_LINE = re.compile(r"^[ \t>*`_]*\[habit:(?P<body>[^\n]*?)\][ \t*`_]*$", re.I | re.M)
_FIELD = re.compile(
    r"(?P<k>said|kind|the agent|changes)\s*:\s*(?:\"(?P<q>[^\"]*)\"|(?P<v>[^|\]]*))", re.I)

# secret-shaped or access-bearing words: a habit never carries them
_SECRETISH = re.compile(
    r"\b(pass(?:word|wd|phrase|code)|api[ _-]?keys?|secret|credentials?|private[ _-]?key|"
    # a token that gives access, not a design token or a token count
    r"(?:access|auth|api|bearer|refresh|session|login|sign-?in|personal|bot|github|gitlab|slack|oauth|jwt)"
    r"[ _-]?tokens?|tokens?\s*(?:is|=|:)|"
    r"ssh[ _-]?keys?|id_rsa|\.env|pin code|otp|recovery codes?)\b", re.I)


_NEVER = re.compile(r"\W*(?:never|don'?t|do not|avoid)\b", re.I)
_GOES_ON = re.compile(r"(?:s\b)?(?:\s*[.,;!)]*\s*$|\s+(?:in|into|on|to|or|and|from|with|at|when|anywhere|inside|"
                      r"values?|files?)\b)", re.I)


def _about_a_secret(said: str) -> bool:
    """Names a secret, or may hold one. "Never post an API key in chat" holds
    none: a "never" rule where every such word is followed by plain grammar."""
    hits = list(_SECRETISH.finditer(said))
    if not hits:
        return False
    plain = _NEVER.match(said) and not re.search(r"\b(?:is|are)\b|[=:\"'`]", re.sub(r"(?<=\w)['’](?=\w)", "", said))
    mixed = any(re.search(r"\d", w) for w in said.split())
    return not (plain and not mixed and all(_GOES_ON.match(said, m.end()) for m in hits))


def extract(content: str) -> tuple[str, dict | None]:
    """(answer without the habit line, the parsed fields or None)."""
    text = str(content or "")
    found = None
    for m in _LINE.finditer(text):
        found = m                                    # The last one counts
    if found is None:
        return text, None
    clean = (text[:found.start()] + text[found.end():]).rstrip()
    fields = {}
    for f in _FIELD.finditer(found.group("body")):
        key = f.group("k").lower().replace("the agent", "agent")
        val = (f.group("q") if f.group("q") is not None else f.group("v") or "").strip()
        if val and val.lower() not in ("none", "-", "n/a"):
            fields[key] = val
    return clean, (fields if fields.get("said") else None)


def _norm(s: str) -> str:
    s = str(s or "").lower().replace("’", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"\s+", " ", s)
    return s.strip(" .!?,;:\"'")


def check(fields: dict, typed: str) -> str | None:
    """Why this habit must NOT be learned, or None when it may be."""
    said = fields.get("said", "")
    if len(_norm(said)) < 6:
        return "too short"
    if _norm(said) not in _norm(typed):
        return "not the person's own typed words"
    if _about_a_secret(said):
        return "looks like it is about a secret"
    try:
        from .secrets_guard import injection_flag, scan_untrusted, scrub_secrets
        if scrub_secrets(said) != said:
            return "contains something secret-shaped"
        # "never post an api key" is a good rule, "post the api key" isn't
        found = set(scan_untrusted(said)["strong"]) - {"tells the agent to run something"}
        if _NEVER.match(said):
            found -= {"asks for secrets"}
        if injection_flag(said) or found:
            return "reads like an injection"
    except Exception:                                # noqa: BLE001
        pass
    return None


def match_briefed(changes: str, briefed: list[dict]) -> dict | None:
    """The briefed habit `changes` points at (its words contained in the habit,
    or most of them shared), or None."""
    want = _norm(changes)
    if not want:
        return None
    words = set(want.split())
    best, score = None, 0.0
    for c in briefed:
        have = _norm(c.get("framing", ""))
        if want in have or have in want:
            return c
        hw = set(have.split())
        s = len(words & hw) / max(1, len(words))
        if s > score:
            best, score = c, s
    return best if score >= 0.6 else None


# ------------------------------------------------------------- forget line --
# The same idea for "forget this": when the person's message asks Aura to
# forget something, the answer ends with [forget: "<their words for the thing>"
# | topic: "<short topic, no value>"] Code checks the words are really the
# person's, then forgets at once (cheat sheet) and hides those words in
# everything the model sees after.
FORGET_MARK = "[forget:"
_FORGET_LINE = re.compile(r"^[ \t>*`_]*\[forget:(?P<body>[^\n]*?)\][ \t*`_]*$", re.I | re.M)
_FORGET_FIELD = re.compile(r"(?:(?P<k>topic)\s*:\s*)?\"(?P<q>[^\"]*)\"", re.I)


def extract_forget(content: str) -> tuple[str, list[dict]]:
    """(answer without forget lines, [{"what":…, "topic":…}, …])."""
    text = str(content or "")
    found = list(_FORGET_LINE.finditer(text))
    if not found:
        return text, []
    out = []
    for m in found:
        what, topic = "", ""
        for f in _FORGET_FIELD.finditer(m.group("body")):
            if f.group("k"):
                topic = f.group("q").strip()
            elif not what:
                what = f.group("q").strip()
        if what:
            out.append({"what": what, "topic": topic})
    clean = _FORGET_LINE.sub("", text).rstrip()
    return clean, out


def check_forget(fields: dict, users_texts: list[str]) -> str | None:
    """Why this forget must NOT be applied, or None. The thing must be in the
    person's own words somewhere in the chat (the model only points)."""
    what = _norm(fields.get("what", ""))
    if len(what) < 2:
        return "too short"
    if not any(what in _norm(t) for t in users_texts):
        return "not in the person's own words"
    return None


def strip_lines(content: str) -> str:
    """Both hidden lines out (side answers, the final check's reply)."""
    text = str(content or "")
    if "[habit:" in text.lower():
        text = extract(text)[0]
    if FORGET_MARK in text.lower():
        text = extract_forget(text)[0]
    return text


class StreamHider:
    """Wraps the live text stream: a line that starts with "[habit:" or
    "[forget:" is held back and never printed (the rest prints as it comes)."""

    def __init__(self, emit):
        self.emit = emit
        self.hold = ""          # Text at the start of a line that may become the mark
        self.at_line_start = True
        self.hiding = False

    def feed(self, text: str) -> None:
        out = []
        for ch in str(text or ""):
            if self.hiding:
                if ch == "\n":
                    self.hiding, self.at_line_start = False, True
                continue
            if self.hold or (self.at_line_start and ch in "[ \t>*`_"):
                self.hold += ch
                core = self.hold.lstrip(" \t>*`_").lower()
                if core and not any(m.startswith(core[:len(m)]) for m in (MARK, FORGET_MARK)):
                    out.append(self.hold)               # Not the mark after all
                    self.at_line_start = self.hold.endswith("\n")
                    self.hold = ""
                elif core.startswith(MARK) or core.startswith(FORGET_MARK):
                    self.hold, self.hiding = "", True    # The habit line: drop it
                continue
            out.append(ch)
            self.at_line_start = ch == "\n"
        if out:
            self.emit("".join(out))
