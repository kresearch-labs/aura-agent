"""date_calc — date maths done by code, never guessed by the model.

Models get durations, weekdays and month arithmetic wrong even with every date
in front of them, so the model asks this tool instead. Python's own dates only:
the same answer on every machine. Time zones are given as UTC offsets
("+05:30", "-08:00"), which need no time-zone database.

Each answer is one plain sentence with full dates (year and weekday included).
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta, timezone

_DATE = re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::\d{2}(?:\.\d+)?)?)?\s*$")
_OFFSET = re.compile(r"^\s*(?:UTC|GMT)?\s*([+-])(\d{1,2})(?::?(\d{2}))?\s*$", re.I)
OPS = ("between", "add", "weekday", "convert", "today")


def _parse(s: str, what: str) -> datetime:
    m = _DATE.match(str(s or ""))
    if not m:
        raise ValueError(f"{what}: write it as YYYY-MM-DD (or YYYY-MM-DD HH:MM), "
                         f"with the year — got {s!r}")
    y, mo, d, h, mi = m.groups()
    return datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0))


def _offset(s: str) -> timezone:
    m = _OFFSET.match(str(s or ""))
    if not m:
        raise ValueError(f"time zone: give a UTC offset like +05:30 or -08:00 — got {s!r}")
    sign, hh, mm = m.groups()
    delta = timedelta(hours=int(hh), minutes=int(mm or 0))
    return timezone(-delta if sign == "-" else delta)


def _show(dt: datetime, with_time: bool) -> str:
    out = dt.strftime("%A %d %B %Y")
    return out + (dt.strftime(" %H:%M") if with_time else "")


def _add_months(d: datetime, months: int) -> datetime:
    total = d.month - 1 + months
    y, m = d.year + total // 12, total % 12 + 1
    day = min(d.day, calendar.monthrange(y, m)[1])      # 31 Jan + 1 month = 28/29 Feb
    return d.replace(year=y, month=m, day=day)


def compute(args: dict, now: datetime | None = None) -> str:
    """The answer to one date question, as a sentence. Raises ValueError with a
    plain reason when the question can't be answered as asked."""
    a = args or {}
    op = str(a.get("op") or "").lower().strip()
    if op not in OPS:
        raise ValueError(f"op is one of: {', '.join(OPS)}")
    if op == "today":
        n = now or datetime.now()
        return f"Today on this computer is {_show(n, True)}."
    timed = bool(re.search(r"\d:\d", str(a.get("date") or "") + str(a.get("date2") or "")))
    d1 = _parse(a.get("date"), "date")
    if op == "weekday":
        return f"{d1.strftime('%d %B %Y')} is a {d1.strftime('%A')}."
    if op == "between":
        d2 = _parse(a.get("date2"), "date2")
        delta = d2 - d1
        days = delta.days
        weeks, rest = divmod(abs(days), 7)
        extra = f" ({weeks} week{'s' if weeks != 1 else ''}" \
                f"{f' and {rest} day' + ('s' if rest != 1 else '') if rest else ''})" if weeks else ""
        hours = ""
        if timed:
            secs = int(abs(delta.total_seconds()))
            hours = f"; {secs // 3600} hours {secs % 3600 // 60} minutes in all"
        direction = "after" if days >= 0 else "before"
        return (f"{_show(d2, timed)} is {abs(days)} day{'s' if abs(days) != 1 else ''}{extra} "
                f"{direction} {_show(d1, timed)}{hours}.")
    if op == "add":
        try:
            amount = int(a.get("amount"))
        except (TypeError, ValueError):
            raise ValueError("amount: a whole number (negative to go back)") from None
        unit = str(a.get("unit") or "days").lower().rstrip("s")
        if unit == "day":
            out = d1 + timedelta(days=amount)
        elif unit == "week":
            out = d1 + timedelta(weeks=amount)
        elif unit == "hour":
            out = d1 + timedelta(hours=amount)
            timed = True
        elif unit == "month":
            out = _add_months(d1, amount)
        elif unit == "year":
            out = _add_months(d1, 12 * amount)
        else:
            raise ValueError("unit is one of: days, weeks, months, years, hours")
        word = "after" if amount >= 0 else "before"
        return (f"{abs(amount)} {unit}{'s' if abs(amount) != 1 else ''} {word} "
                f"{_show(d1, timed)} is {_show(out, timed)}.")
    # convert: a time from one UTC offset to another
    src = _offset(a.get("from_tz"))
    dst = _offset(a.get("to_tz"))
    moved = d1.replace(tzinfo=src).astimezone(dst)
    return (f"{_show(d1, True)} at UTC{a.get('from_tz')} is {_show(moved.replace(tzinfo=None), True)} "
            f"at UTC{a.get('to_tz')}.")


def register(mediator, dispatch: dict) -> None:
    """The date_calc tool: reads nothing, changes nothing."""
    from ..mediator import BlastRadius, ToolSpec

    def _run(args):
        try:
            return compute(args or {})
        except ValueError as e:
            return f"date_calc: {e}"
    mediator.register(ToolSpec("date_calc", BlastRadius.READ, lambda a: None), plan_safe=True)
    dispatch["date_calc"] = _run
