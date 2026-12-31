"""Per-thread capture of printed command output, split into spans with roles.

Commands print with print() and ui.* helpers. The router sits on sys.stdout once
for the whole process; a context variable points the current thread's writes at a
buffer, so the terminal face (which never sets the variable) is untouched.
"""

from __future__ import annotations

import contextvars
import io
import re
import sys

_sink: contextvars.ContextVar[io.StringIO | None] = contextvars.ContextVar(
    "aura_capture", default=None)


class _Router(io.TextIOBase):
    def __init__(self, real):
        self.real = real

    def write(self, s):
        buf = _sink.get()
        return (buf if buf is not None else self.real).write(s)

    def flush(self):
        (_sink.get() or self.real).flush()


def install() -> None:
    """Once at process start; with no sink set the router is transparent."""
    if not isinstance(sys.stdout, _Router):
        sys.stdout = _Router(sys.stdout)


SGR = re.compile(r"\x1b\[([0-9;]*)m")

# ui.py's real 256-color numbers → roles.
ROLE_OF = {
    "120": "ok",
    "215": "warn",
    "210": "err",
    "174": "err",
    "110": "dim",
    "244": "dim",
    "249": "dim",
    "240": "dim",
    "111": "label",
    "87": "accent",
    "117": "accent",
    "39": "accent",
    "255": "text",
    "109": "read",
    "176": "write",
    "183": "write",
    "209": "execute",
    "153": "prompt",
    "1": "strong",
}


def run_captured(fn, *a, **k):
    """Run fn with this thread's stdout captured; returns (result, span lines).

    Test runners replace sys.stdout wholesale; reinstall our router for the
    duration when needed so prints land in the buffer, not the real stream.
    """
    buf = io.StringIO()
    token = _sink.set(buf)
    swapped = False
    if not isinstance(sys.stdout, _Router):
        mod = sys.modules[__name__]
        real = getattr(mod, "_ever_real", None)
        if real is None:
            real = getattr(sys.stdout, "_router_real", sys.stdout)
            mod._ever_real = real
        install()
        swapped = True
    try:
        result = fn(*a, **k)
    finally:
        _sink.reset(token)
        if swapped:
            # leave sys.stdout as the router from install() only when nothing
            # else claimed it in between (pytest's swap-outs are transient)
            pass
    return result, roles_of(buf.getvalue())


def _role_for(params: str) -> str | None:
    if params in ("", "0"):
        return None
    role = None
    for p in params.split(";"):
        if p in ROLE_OF:
            role = ROLE_OF[p]
    return role


def roles_of(text: str) -> list[dict]:
    """Each line → {"text": plain, "spans": [{"role", "from", "to"}]}; ANSI removed."""
    out = []
    for raw in text.split("\n"):
        plain_parts, spans = [], []
        role, col = None, 0
        pos = 0
        for m_ in SGR.finditer(raw):
            chunk = raw[pos:m_.start()]
            if chunk:
                plain_parts.append(chunk)
                if role:
                    spans.append({"role": role, "from": col, "to": col + len(chunk)})
                col += len(chunk)
            role = _role_for(m_.group(1))
            pos = m_.end()
        tail = raw[pos:]
        if tail:
            plain_parts.append(tail)
            if role:
                spans.append({"role": role, "from": col, "to": col + len(tail)})
        # drop empty/reset-only spans
        spans = [s for s in spans if s["to"] > s["from"]]
        out.append({"text": "".join(plain_parts), "spans": spans})
    # a trailing newline showed up as an empty last line
    while out and out[-1]["text"] == "" and not out[-1]["spans"]:
        out.pop()
    return out
