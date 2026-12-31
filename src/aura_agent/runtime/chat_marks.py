"""Small marks beside a project's chats: which one works, waits for an answer,
or has an answer nobody has looked at. They are files, because every project has
its own running Aura and the chat list shows all projects of a profile.

  <notebook>/sessions/.marks/<chat id>.working | .asks | .fresh
"""
from __future__ import annotations

import os
import re
from pathlib import Path

LIVE = ("working", "asks")               # True only while the process that wrote them runs


def _dir(eng) -> Path:
    return Path(eng) / "sessions" / ".marks"


def put(eng, chat: str, kind: str) -> None:
    if not re.fullmatch(r"[\w-]{1,80}", chat or ""):
        return
    try:
        _dir(eng).mkdir(parents=True, exist_ok=True)
        (_dir(eng) / f"{chat}.{kind}").write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass                                 # A mark never stops a chat


def drop(eng, chat: str, *kinds: str) -> None:
    for kind in kinds or (*LIVE, "fresh"):
        try:
            (_dir(eng) / f"{chat}.{kind}").unlink(missing_ok=True)
        except (OSError, ValueError):
            pass


def read(eng) -> dict[str, set[str]]:
    """{chat id: its marks}; what a crashed Aura left behind is cleared."""
    from ..running import alive
    out: dict[str, set[str]] = {}
    try:
        files = list(_dir(eng).iterdir())
    except OSError:
        return out
    known: dict[int, bool] = {}
    for f in files:
        chat, _, kind = f.name.rpartition(".")
        if kind in LIVE:
            try:
                pid = int(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue                     # Being written or removed right now
            if pid not in known:
                known[pid] = alive(pid)
            if not known[pid]:
                drop(eng, chat, kind)
                continue
        out.setdefault(chat, set()).add(kind)
    return out
