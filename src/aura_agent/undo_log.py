"""undo_log.py — what each of Aura's edits changed, so an undo takes back that
and nothing else.

Every write by a file tool adds one line to .shadow/edits.jsonl: which file,
its content before and after (stored once each under .shadow/blobs), and the
chat. Undo removes the difference between the two from the file as it is now;
lines changed since by anyone else stay, and when they are the same lines the
undo refuses and touches nothing.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import secrets
import time
from pathlib import Path


class Refused(Exception):
    """An undo that would guess or overwrite — the message says why."""


def _copy(root: Path) -> str:
    """The name of the project's separate copy `root` is, else ''."""
    from .worktree import DIR
    return Path(root).name if Path(root).parent.name == DIR else ""


def chat_of(mediator) -> str:
    """The id of the chat this mediator is working for."""
    chat = getattr(getattr(mediator, "loop", None), "snap_chat", "")
    session = getattr(mediator, "_history_session", None)
    return chat or str((getattr(session, "meta", None) or {}).get("id") or "")


def store(shadow: Path, data: bytes) -> str:
    """Keep content once under blobs/ and return its id."""
    sha = hashlib.sha256(data).hexdigest()[:12]
    p = Path(shadow) / "blobs" / sha / "content"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return sha


def _load(shadow: Path, sha: str | None) -> bytes | None:
    if not sha:
        return None                       # The file did not exist
    try:
        return (Path(shadow) / "blobs" / sha / "content").read_bytes()
    except OSError:
        raise Refused("the saved version is missing") from None


def _add(shadow: Path, row: dict) -> None:
    from .sessions import locked_append
    locked_append(Path(shadow) / "edits.jsonl", json.dumps(row) + "\n")


def tracked(tool, root: Path, shadow: Path, mediator=None):
    """`tool`, a call that writes args["path"], with its edit recorded."""
    def run(args):
        from .tools.fs import _resolve_in_root
        try:
            path = _resolve_in_root(root, args.get("path"))
            before = path.read_bytes() if path.is_file() else None
        except Exception:                 # noqa: BLE001 — the tool gives the reason
            return tool(args)
        try:
            return tool(args)
        finally:
            try:
                _record(Path(shadow), Path(root), path, before, mediator)
            except OSError:
                pass                      # A write is never lost over its record
    return run


def _new_id() -> int:
    """The time in nanoseconds, and different for every edit: a clock that moves
    only every 1/64 second (Windows) gives quick edits the same time, and undoing
    one would then close the other."""
    return time.time_ns() + secrets.randbelow(10_000_000)


def _record(shadow: Path, root: Path, path: Path, before: bytes | None, mediator) -> None:
    after = path.read_bytes() if path.is_file() else None
    if after is None or after == before:
        return
    top = root.resolve()
    file = path.relative_to(top).as_posix() if top in path.parents else str(path)
    _add(shadow, {"id": _new_id(), "file": file, "copy": _copy(root),
                  "chat": chat_of(mediator),
                  "step": int(getattr(getattr(mediator, "loop", None), "_step", 0) or 0),
                  "before": None if before is None else store(shadow, before),
                  "after": store(shadow, after)})


def edits(shadow: Path, root: Path, chat: str | None, undone_too: bool = False) -> list[dict]:
    """This chat's edits (None = every chat's), oldest first, without the undone ones."""
    try:
        lines = (Path(shadow) / "edits.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows, undone = [], set()
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue                      # A line cut short by a crash
        if "undone" in row:
            undone.add(row["undone"])
        else:
            rows.append(row)
    return [r for r in rows if (undone_too or r["id"] not in undone) and chat in (None, r["chat"])
            and r["copy"] == _copy(root)]


def take_back(before: list, after: list, now: list) -> list:
    """`now` without the change that turned `before` into `after`. Everything
    else in `now` stays; Refused when those same lines were changed since."""
    def changes(new):
        ops = difflib.SequenceMatcher(None, after, new, autojunk=False).get_opcodes()
        return [(a, b, new[c:d]) for tag, a, b, c, d in ops if tag != "equal"]
    later = changes(now)
    ours = [c for c in changes(before) if c not in later]       # The rest is back already
    for a, b, _ in ours:
        for c, d, _ in later:
            if (a <= d and c <= b) if a == b or c == d else (a < d and c < b):
                raise Refused("those lines were changed since")
    out = list(after)
    for a, b, new in sorted(later + ours, key=lambda x: x[:2], reverse=True):
        out[a:b] = new
    return out


def _without(before: bytes | None, after: bytes, now: bytes) -> bytes | None:
    if now in (before, after):
        return before
    if before is None or b"\0" in before + after + now:         # New or not text: all or nothing
        raise Refused("the file was changed since")

    # An editor may have saved the file with other line endings: that is not a
    # change to its lines, and the file keeps the endings it has now.
    ending = _ending(now)
    if ending and _ending(after) and ending != _ending(after):
        before, after = (x.replace(b"\r\n", b"\n").replace(b"\n", ending) for x in (before, after))
        if now == after:
            return before

    def split(raw: bytes) -> list[str]:
        return raw.decode("utf-8", "surrogateescape").splitlines(keepends=True)
    return "".join(take_back(split(before), split(after), split(now))
                   ).encode("utf-8", "surrogateescape")


def _ending(raw: bytes) -> bytes:
    """The line ending every line of the file uses, or b"" when they are mixed."""
    crlf, lf = raw.count(b"\r\n"), raw.count(b"\n")
    return b"\r\n" if crlf and crlf == lf else b"\n" if lf and not crlf else b""


def undo(shadow: Path, root: Path, rows: list[dict]) -> list[str]:
    """Take these edits back, newest first. All of them or, with Refused, none.
    A file the edit created is removed. Returns the files."""
    root, texts = Path(root), {}
    for row in reversed(rows):
        name = row["file"]
        if name not in texts:
            if not (root / name).is_file():
                raise Refused(f"{name} is not there any more, so nothing was undone.")
            texts[name] = (root / name).read_bytes()
        try:
            texts[name] = _without(_load(shadow, row["before"]), _load(shadow, row["after"]),
                                   texts[name])
        except Refused as e:
            raise Refused(f"{name}: {e}, so nothing was undone.") from None
    for name, data in texts.items():
        if data is None:
            (root / name).unlink()
        else:
            (root / name).write_bytes(data)
    close(shadow, rows)
    return list(texts)


def close(shadow: Path, rows: list[dict]) -> None:
    """These edits can't be undone any more."""
    for row in rows:
        _add(shadow, {"undone": row["id"]})
