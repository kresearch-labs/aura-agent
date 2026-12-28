"""when.py — a time said in words, read exactly or not at all.

"every monday at 9am: plan the week" → every Monday at 09:00, "plan the week".
Words that don't say when clearly give None: the caller asks. Aura never
guesses a schedule (a guess once made "every morning at 9" run every hour).
"""
from __future__ import annotations

import re
import time

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_DAY = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?s?"
_CLOCK = r"(?:\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)|\d{1,2}:\d{2}|noon|midnight)"
_SEP = r"(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s+)"

_PIECES = [
    ("in", rf"in\s+(?P<in_n>\d+|an?|one)\s*(?P<in_u>minutes?|mins?|m|hours?|hrs?|h|days?|d)"),
    ("every", r"(?:every|each)\s+(?:(?P<n>\d+)\s*)?(?P<u>minute|min|hour|hr|day|week)s?"),
    ("every_word", r"hourly|daily|weekly"),
    ("weekdays", r"(?:(?:every|each|on)\s+)?(?:weekdays?|working\s+days?)"),
    ("weekends", r"(?:(?:every|each|on|at)\s+)?(?:the\s+)?weekends?"),
    ("weekly_day", rf"(?:every|each)\s+{_DAY}(?:{_SEP}{_DAY})*"),
    ("next_day", rf"(?:(?:on\s+)?next|this)\s+{_DAY}"),
    ("on_day", rf"on\s+{_DAY}(?:{_SEP}{_DAY})*"),
    ("part", r"(?:(?:every|each)\s+)(?P<part>morning|afternoon|evening|night)"),
    ("in_part", r"in\s+the\s+(?P<ipart>morning|afternoon|evening)|at\s+night"),
    ("tonight", r"tonight"), ("today", r"today"),
    ("tomorrow", r"tomorrow(?:\s+(?P<tpart>morning|afternoon|evening|night))?"),
    ("at", rf"(?:at|by)\s+(?P<at>{_CLOCK}|\d{{1,2}})"),
    ("clock", rf"(?P<clock>{_CLOCK})"),
]
_RX = [(k, re.compile(rf"(?:{p})(?!\w|:\d)", re.I)) for k, p in _PIECES]
_GAP = re.compile(r"[\s,]*")
# Said, but nothing Aura can keep: don't read the rest as if it weren't there
_CANT = re.compile(
    r"\b(?:every|each)\s+(?:other|second|third|few|month|quarter|year|\d)|\b(?:monthly|yearly|annually)\b"
    r"|\bon\s+the\s+\d|\b\d{1,2}(?:st|nd|rd|th)\b|\b\d{4}-\d\d-\d\d\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d|\b\d{1,2}\s+"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", re.I)
# "… at 9:00 and 17:00", "at 25:00": more was said about the time than was read
_MORE = re.compile(r"(?:and|or|at|until|till|from|between|except)\s+\S*\d|(?:am|pm)\b", re.I)
UNSURE = ("Aura isn't sure when that should run. Say it like “every day at 09:00: …”, "
          "“every monday at 9am: …”, “every 2 hours: …”, “tomorrow at 15:00: …” or "
          "“in 30 minutes: …”.")


def _run(text: str, start: int) -> tuple[int, list]:
    """The time words that stand together from `start`."""
    pos, found = start, []
    while True:
        gap = _GAP.match(text, pos).end() if found else pos
        for kind, rx in _RX:
            m = rx.match(text, gap)
            if m:
                found.append((kind, m))
                pos = m.end()
                break
        else:
            return pos, found


def _days_in(words: str) -> list[int]:
    return sorted({next(i for i, d in enumerate(DAYS) if d.startswith(w[:3].lower()))
                   for w in re.findall(_DAY, words, re.I)})


def _clock(words: str, part: str) -> tuple[int, int] | None:
    w = words.lower().replace(".", "").strip()
    if w in ("noon", "midnight"):
        return (12, 0) if w == "noon" else (0, 0)
    m = re.match(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$", w)
    if not m:
        return None
    hh, mm, half = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if half:
        if not 1 <= hh <= 12:
            return None
        hh = hh % 12 + (12 if half == "pm" else 0)
    elif part in ("afternoon", "evening", "night") and 1 <= hh < 12:
        hh += 12                                    # "every evening at 7"
    return (hh, mm) if hh < 24 and mm < 60 else None


def _schedule(found: list, now: float) -> dict | None:
    got = {k: m for k, m in found}
    if len(got) != len(found):
        return None                                 # The same thing said twice
    part = next((m.group(g).lower() for k, g in (("part", "part"), ("in_part", "ipart"),
                                                 ("tomorrow", "tpart"))
                 if (m := got.get(k)) and m.group(g)), "")
    if "tonight" in got or ("in_part" in got and not part):
        part = "night"
    at = None
    if "at" in got or "clock" in got:
        if "at" in got and "clock" in got:
            return None
        at = _clock(got["at"].group("at") if "at" in got else got["clock"].group("clock"), part)
        if at is None:
            return None
    kinds = set(got) - {"at", "clock", "in_part"}
    if "in" in kinds:
        if len(got) > 1:
            return None
        n = got["in"].group("in_n").lower()
        n = int(n) if n.isdigit() else 1
        unit = {"m": 60, "h": 3600, "d": 86400}[got["in"].group("in_u")[0].lower()]
        return {"kind": "once", "at_ts": round(now + n * unit)} if n else None
    if kinds & {"today", "tonight", "tomorrow", "next_day"}:
        if len(kinds) > 1 or at is None:
            return None
        ahead = 1 if "tomorrow" in kinds else 0
        lt = time.localtime(now)
        if "next_day" in kinds:
            day = _days_in(got["next_day"].group(0).split()[-1])[0]
            ahead = (day - lt.tm_wday) % 7 or 7
        ts = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + ahead, *at, 0, 0, 0, -1))
        return {"kind": "once", "at_ts": round(ts)} if ts > now else None
    days = None
    if "weekdays" in kinds:
        days = [0, 1, 2, 3, 4]
    elif "weekends" in kinds:
        days = [5, 6]
    elif "weekly_day" in kinds:
        days = _days_in(re.sub(r"^\w+\s+", "", got["weekly_day"].group(0)))
    elif "on_day" in kinds:
        # "every week on friday" is clear; "on friday" alone could be once
        if "every" not in kinds and "every_word" not in kinds:
            return None
        days = _days_in(re.sub(r"^\w+\s+", "", got["on_day"].group(0)))
    n, unit = 1, ""
    if "every" in kinds:
        n, unit = int(got["every"].group("n") or 1), got["every"].group("u").lower()
    elif "every_word" in kinds:
        unit = {"hourly": "hour", "daily": "day", "weekly": "week"}[got["every_word"].group(0).lower()]
    if days is not None:
        if at is None or n != 1 or unit not in ("", "week") or len(kinds - {"every", "every_word"}) != 1:
            return None
        return {"kind": "daily", "hh": at[0], "mm": at[1], "days": days}
    if unit:
        if at is None and "part" not in kinds:
            sec = {"minute": 60, "min": 60, "hour": 3600, "hr": 3600,
                   "day": 86400, "week": 604800}[unit] * n
            return {"kind": "interval", "seconds": sec} if sec else None
        if unit != "day" or n != 1 or at is None:
            return None
    elif at is None or kinds - {"part"}:
        return None
    return {"kind": "daily", "hh": at[0], "mm": at[1]}


def read(text: str, now: float | None = None) -> tuple[dict | None, str]:
    """(schedule, the task without the time words) — (None, text) when it isn't clear."""
    now = time.time() if now is None else now
    t = " ".join((text or "").split())
    # Only the part before "when: task" can say when
    if _CANT.search(re.sub(r"\b(?:every|each)\s+\d+\s*(?:minute|min|hour|hr|day|week)s?\b", " ",
                           re.split(r":\s", t, maxsplit=1)[0], flags=re.I)):
        return None, t
    end, found = _run(t, 0)
    if found:
        sched = _schedule(found, now)
        rest = t[end:].strip(" :-–—,")
        return (sched, rest) if sched and not _MORE.match(t[end:].lstrip(" ,")) else (None, t)
    # "remind me at 3pm tomorrow to check the deploy", "check the news every morning at 9"
    for m in re.finditer(r"(?<=\s)\w", t):
        end, found = _run(t, m.start())
        if found and {k for k, _ in found} - {"at", "clock", "in_part"}:
            sched = _schedule(found, now)
            if sched is None or _MORE.match(t[end:].lstrip(" ,")):
                return None, t
            rest = " ".join((t[:m.start()] + t[end:]).split()).strip(" :-–—,")
            return sched, rest
    return None, t


def check(s: dict) -> dict:
    """A schedule built with buttons, checked. ValueError says what is wrong."""
    kind = s.get("kind")
    try:
        if kind == "interval":
            sec = int(s["seconds"])
            if not 60 <= sec <= 366 * 86400:
                raise ValueError("a job can run at most once a minute")
            return {"kind": kind, "seconds": sec}
        if kind == "daily":
            hh, mm = int(s["hh"]), int(s["mm"])
            if not (0 <= hh < 24 and 0 <= mm < 60):
                raise ValueError("that time doesn't exist")
            out = {"kind": kind, "hh": hh, "mm": mm}
            if s.get("days") is not None:
                days = sorted({int(d) for d in s["days"]})
                if not days or days[0] < 0 or days[-1] > 6:
                    raise ValueError("choose at least one day")
                if len(days) < 7:
                    out["days"] = days
            return out
        if kind == "once":
            at = float(s["at_ts"])
            if at <= time.time():
                raise ValueError("that time has already passed")
            return {"kind": kind, "at_ts": round(at)}
    except (KeyError, TypeError) as e:
        raise ValueError("choose when the job should run") from e
    raise ValueError("choose when the job should run")
