"""What the model is writing right now, read from a tool call that is still
arriving. For the screen only: the call itself runs from the finished arguments.
"""
from __future__ import annotations

import json
import re

_PATH = re.compile(r'"path"\s*:\s*"((?:[^"\\]|\\.)*)"')
_BODY = re.compile(r'"(?:content|new_string|new_source)"\s*:\s*"')
_STR = re.compile(r'(?:[^"\\]|\\.)*')
_ESCAPES = re.compile(r'\\(.)', re.S)


def _text(raw: str) -> str:
    try:
        return json.loads(f'"{raw}"')
    except ValueError:
        return ""


def peek(raw: str) -> dict:
    """{"path", "lines", "tail"}: the file, how many lines so far, and the
    newest of them. Empty values for what has not arrived."""
    out = {"path": "", "lines": 0, "tail": []}
    if m := _PATH.search(raw):
        out["path"] = _text(m.group(1))
    starts = list(_BODY.finditer(raw))
    if not starts:
        return out
    body = _STR.match(raw, starts[-1].end()).group(0)
    if not body:
        return out
    breaks = [m.start() for m in _ESCAPES.finditer(body) if m.group(1) == "n"]
    out["lines"] = len(breaks) + 1
    newest = body[breaks[-4] + 2:] if len(breaks) >= 4 else body
    text = _text(newest)
    if not text:                         # A \uXXXX cut in the middle
        text = _text(re.sub(r"\\u[0-9a-fA-F]{0,3}$", "", newest))
    out["tail"] = [ln[:160].rstrip() for ln in text.split("\n") if ln.strip()][-3:]
    return out
