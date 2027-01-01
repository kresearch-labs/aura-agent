"""sessions.py — jsonl session persistence + tail-replay resume.

One file per session: engagement/sessions/<ts>-<slug>.jsonl
Each line: {seq, ts, role, content?, tool_calls?, tool_call_id?, name?, meta?}
plus records: {"record": "compact", ...} and {"record": "settings",
"settings": {...}} — everything this session runs with (model, budget,
features, mode, ...); the last one wins, so /resume brings it back.
Resume = rebuild the message list → continue. Crash-safe: every line is
self-contained, partial trailing line is ignored on load.

A long chat is a chain of parts (chat_parts.py): this file is the current
part; finished parts sit unchanged in <name>.parts/ with their index. The
model works from the current part only; history (restore, fork, search)
reads the parts too.

The whole chat stays in the jsonl. Opening a chat reads only the recent
part: each compaction also writes <name>.view.json — the message list right
after it, and where in the jsonl that point is — so a chat of weeks opens
from its last compaction instead of from its first line. A view that does
not match the jsonl is ignored and the chat is read from the start.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import threading
import time
import weakref
from pathlib import Path

_LAZY_PATHS: set[Path] = set()
_LAZY_PATH_LOCK = threading.Lock()
_LAZY_RESERVATIONS = ".lazy-reservations"
_LAZY_ID = re.compile(r"[0-9a-f]{6,64}")

_IS_WIN = os.name == "nt"


class _FileReservation:
    """A persistent marker whose live lock, not its pathname, is exclusive."""

    def __init__(self, fd: int):
        self._fd: int | None = fd

    def close(self) -> None:
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            if _IS_WIN:
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            os.close(fd)


def _try_file_reservation(path: Path) -> _FileReservation | None:
    """Take a nonblocking lifetime lock without ever unlinking its marker."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0)
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        if _IS_WIN:
            import msvcrt
            if os.lseek(fd, 0, os.SEEK_END) == 0:
                os.write(fd, b"\0")
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return None
        raise
    return _FileReservation(fd)


def _path_reservation(sessions_dir: Path, path: Path) -> Path:
    normalized = os.path.normcase(os.path.abspath(path))
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return sessions_dir / _LAZY_RESERVATIONS / f"path-{digest}.lock"


def _reserved_ids(sessions_dir: Path) -> set[str]:
    """IDs already reserved by the lazy-allocation protocol."""
    result = set()
    for marker in (sessions_dir / _LAZY_RESERVATIONS).glob("id-*.lock"):
        cid = marker.stem.removeprefix("id-")
        if _LAZY_ID.fullmatch(cid):
            result.add(cid)
    return result


def _reserve_id(sessions_dir: Path) -> tuple[str, _FileReservation]:
    coordinator = None
    for attempt in range(128):
        coordinator = _try_file_reservation(
            sessions_dir / _LAZY_RESERVATIONS / "allocation.lock")
        if coordinator is not None:
            break
        time.sleep(0.005)
    if coordinator is None:
        raise RuntimeError("could not coordinate lazy session id allocation")
    try:
        for attempt in range(32):
            cid = new_id(sessions_dir)
            if attempt >= 4:
                cid = hashlib.sha256(f"{cid}:{attempt}".encode("utf-8")).hexdigest()[:6]
            if not _LAZY_ID.fullmatch(cid):
                continue
            used = _used_ids(sessions_dir) | _reserved_ids(sessions_dir)
            if any(u.startswith(cid) or cid.startswith(u) for u in used if u):
                continue
            reservation = _try_file_reservation(
                sessions_dir / _LAZY_RESERVATIONS / f"id-{cid}.lock")
            if reservation is not None:
                return cid, reservation
    finally:
        coordinator.close()
    raise RuntimeError("could not reserve a unique lazy session id")


def _discard_lazy_reservation(
        path: Path, reservations: tuple[_FileReservation, ...] = ()) -> None:
    """Release an unused lazy reservation without retaining the Session."""
    with _LAZY_PATH_LOCK:
        _LAZY_PATHS.discard(path)
    for reservation in reservations:
        reservation.close()


def _release_lazy_reservation(session: "Session") -> None:
    finalizer = getattr(session, "_lazy_finalizer", None)
    if finalizer is not None:
        session._lazy_finalizer = None
        finalizer()

VIEW_VERSION = 3
VIEW_TAIL = 4096               # Bytes before the view's offset that must still match
VIEW_FROM_BYTES = 256 * 1024   # A chat read in full this big gets a view for next time


def _compact_brief(rec: dict) -> dict:
    """What is kept in memory about one compaction (the summary itself is
    in the message list and in the jsonl)."""
    return {k: rec.get(k) for k in ("seq", "ts", "kept", "dropped")}


def locked_append(path: Path, line: str, wait: float = 2.0) -> int:
    """Append one line under a lock every Aura writer takes. Returns the file size
    after.
    """
    data = line.encode("utf-8")
    with open(path, "ab") as f:
        got = False
        t0 = time.monotonic()
        try:
            if _IS_WIN:
                import msvcrt
                while True:
                    try:
                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)   # Byte 0 = the chat's lock
                        got = True
                        break
                    except OSError:
                        if time.monotonic() - t0 > wait:
                            break
                        time.sleep(0.02)
                f.seek(0, os.SEEK_END)
            else:
                import fcntl
                while True:
                    try:
                        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        got = True
                        break
                    except OSError:
                        if time.monotonic() - t0 > wait:
                            break
                        time.sleep(0.02)
            f.write(data)
            f.flush()
            return f.tell()
        finally:
            if got:
                try:
                    if _IS_WIN:
                        import msvcrt
                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass


def legacy_id(filename: str) -> str:
    """The id of a chat made before ids were written in the file: from its
    first file name (6 hex characters)."""
    import hashlib
    return hashlib.sha1(Path(filename).stem.encode("utf-8")).hexdigest()[:6]


def _used_ids(sessions_dir: Path | None) -> set[str]:
    used: set[str] = set()
    try:
        if sessions_dir is not None and Path(sessions_dir).exists():
            from .session_store import list_sessions
            used = {s.get("id", "") for s in list_sessions(Path(sessions_dir).parent)}
    except Exception:                                # noqa: BLE001
        used = set()
    return used


def new_id(sessions_dir: Path | None = None) -> str:
    """A new chat's id: 6 random hex characters, not one already in use in
    this project (a 7th when the 6 ever run out of room)."""
    import secrets
    used = _used_ids(sessions_dir)
    for n in (6, 6, 6, 7, 8):
        cid = secrets.token_hex(4)[:n]
        if not any(u.startswith(cid) or cid.startswith(u) for u in used if u):
            return cid
    return secrets.token_hex(6)


def slugify(s: str, n: int = 24) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s).strip("-").lower()
    return s[:n] or "session"


# what a message keeps in memory. The original record seq is preserved for the
# API; internal metadata (including seq, by and ts) is stripped by
# notes.for_wire before anything is sent to the model.
_MSG_KEYS = ("seq", "role", "content", "tool_calls", "tool_call_id", "name", "by",
             "native",      # wire_native: thinking / reasoning to send back
             "shown",       # What the person typed, when the text is a command's (never sent)
             "talk")        # Said in discuss mode — sent with the [TALK] label # wire_native: thinking / reasoning to send back

# A tool result longer than this is kept short in the chat file (memory
# rebuild, Part C): measured on real chats, tool output was ~75% of all saved
# data. The live view keeps the whole output for the work in progress.
TOOL_KEEP_CHARS = 1_200
_ERR_LINE = re.compile(r"(?i)(error|exception|traceback|failed|fatal|denied|not found|"
                       r"exit(?:ed)?(?: with)?(?: code)? [1-9])")


def _short_structured_failure(text: str) -> str | None:
    """Bound a canonical non-ok result without clipping its JSON syntax."""
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("status"), str) \
            or parsed["status"] == "ok":
        return None
    status = parsed["status"]
    key = "result" if parsed.get("result") else "error"
    value = parsed.get("result") or parsed.get("error") or text
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, default=str)

    def encoded(body: str) -> str:
        return json.dumps({"status": status, key: body}, ensure_ascii=False)

    if len(encoded(value)) <= TOOL_KEEP_CHARS:
        return encoded(value)
    lo, hi = 0, len(value)
    best = None
    while lo <= hi:
        keep = (lo + hi) // 2
        head = min(500, keep)
        tail_start = max(head, len(value) - keep + head)
        candidate = value[:head]
        if keep < len(value):
            candidate += " …[truncated]… "
        candidate += value[tail_start:]
        if len(encoded(candidate)) <= TOOL_KEEP_CHARS:
            best = candidate
            lo = keep + 1
        else:
            hi = keep - 1
    return encoded(best) if best is not None else None


def short_tool_output(text: str) -> str:
    """How a long tool output is kept in the chat file: its start, its error
    lines (whether it worked), and how much was left out."""
    structured = _short_structured_failure(text)
    if structured is not None:
        return structured
    lines = text.splitlines()
    errs = [ln.strip()[:200] for ln in lines if _ERR_LINE.search(ln)][:6]
    head = text[:500].rstrip()
    return (head + "\n[… " + f"{len(text) - len(head):,} more characters of output not kept in "
            "the chat file — run the tool again to see them]"
            + ("\nerror lines:\n" + "\n".join(errs) if errs else ""))


class Session:
    def __init__(self, path: Path, *, persist_view: bool = True):
        self.path = path
        self._persist_view = persist_view
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.seq = 0
        self.messages: list[dict] = []
        self.compacts: list[dict] = []   # Compaction history (append-only)
        self.settings: dict = {}         # What this session runs with
        self.title: str = ""              # Set by a title record
        # The chat's own record.
        self.meta: dict = {}
        self.flags: dict = {}
        # Chat-lived state (mode, allowances, nos) — the newest
        # `chatstate` record in the file wins (see record_chat_state).
        self.chat_state: dict = {}
        self.branch_epoch: int = 0       # Transcript branch generation (rewinds)
        # a new chat holds its lines until the user's first message: opening
        # Aura and leaving writes nothing (hold())
        self._held: list[str] | None = None
        # another Aura writing this same chat (a second terminal on it):
        # noticed by the file growing between our own writes
        self.other_writer = False
        # Head records (meta/title/settings/flags/chatstate) are re-carried
        # into a new part only when the kind CHANGED during the finished part;
        # the loader takes absent kinds from the finished parts (newest-wins
        # preserved exactly).
        self._head_dirty: set[str] = set()
        self._kinds_seen: set[str] = set()
        self._size = None
        self._reserved_id: str | None = None
        self._lazy_finalizer = None
        self.part = 1                    # Which part of the chat this file is
        self._load()

    # ------------------------------------------------------------------ load
    def _load(self) -> None:
        """Rebuild the message list; tolerate a partial tail. `compact` records
        rewrite the message list in place (: compaction persists across resume
        — no resurrection of compacted turns). Starts from the view of the last
        compaction when it matches the file; else from the first line.
        """
        if not self.path.exists():
            return
        start = self._open_view()
        with self.path.open("rb") as f:
            f.seek(start)
            for raw in f:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue  # Partial write from a crash — skip
                self._take(rec)
        self._fill_missing_kinds()
        if (self._persist_view and not start and self.compacts
                and self.path.stat().st_size > VIEW_FROM_BYTES):
            self._save_view()               # The next open starts from here

    def _fill_missing_kinds(self) -> None:
        """Head-record kinds the current part file never mentions come from
        the finished parts, newest first (they were written after all older
        copies, so taking the newest surviving copy IS newest-wins)."""
        try:
            missing = set(self._HEAD_KINDS) - set(self._kinds_seen)
            if not missing:
                return
            from .chat_parts import _read_jsonl, part_files
            for f in reversed(part_files(self.path)):
                caps: dict = {}
                for r in _read_jsonl(f):
                    k = r.get("record")
                    if k in missing:
                        caps[k] = r        # Last occurrence = newest in this part
                for k, r in caps.items():
                    self._take(r)
                missing -= set(caps)
                if not missing:
                    break
        except Exception:                  # noqa: BLE001 — restore never blocks a load
            pass

    _HEAD_KINDS = frozenset(
        {"meta", "title", "settings", "flags", "chatstate", "branch"})

    def _take(self, rec: dict) -> None:
        """One jsonl record into the in-memory state."""
        self.seq = max(self.seq, rec.get("seq", 0))
        kind = rec.get("record")
        if kind in self._HEAD_KINDS or kind == "part":
            self._kinds_seen.add(kind)
        if rec.get("record") == "compact":
            self.compacts.append(_compact_brief(rec))
            self._apply_compact_record(rec)
            return
        if rec.get("record") == "settings":
            if isinstance(rec.get("settings"), dict):
                self.settings = rec["settings"]
            return
        if rec.get("record") == "title":
            self.title = str(rec.get("title") or "")
            return
        if rec.get("record") == "meta":
            if not self.meta:              # The first one is the chat's
                self.meta = {k: rec.get(k) for k in ("id", "created", "parent", "forked_at")}
            return
        if rec.get("record") == "flags":
            self.flags.update({k: v if k == "copy" else bool(v)
                               for k, v in (rec.get("flags") or {}).items()})
            return
        if rec.get("record") == "chatstate":
            if isinstance(rec.get("state"), dict):
                self.chat_state = dict(rec["state"])   # The newest record wins
            return
        if rec.get("record") == "branch":
            self.branch_epoch = max(self.branch_epoch, int(rec.get("epoch") or 0))
            return
        if rec.get("record") == "part":
            self.part = int(rec.get("n") or 1)
            return
        if rec.get("record") == "carry":
            # the view carried over from the finished part: read from there
            self.messages += self._part_tail(str(rec.get("prev") or ""),
                                             int(rec.get("count") or 0))
            return
        msg = {k: v for k, v in rec.items()
               if k in _MSG_KEYS and v is not None}
        if rec.get("ts") and msg.get("role") in ("user", "assistant", "tool"):
            from .notes import is_users_words
            if msg.get("role") in ("assistant", "tool") or is_users_words(rec):
                msg["ts"] = rec["ts"]
        if msg.get("role"):
            self.messages.append(msg)

    def _part_tail(self, name: str, count: int, depth: int = 0) -> list[dict]:
        """The last `count` messages of a finished part file (following its own
        carry line back when it holds fewer)."""
        if not name or count <= 0 or depth > 50:
            return []
        try:
            from .chat_parts import _read_jsonl, parts_dir
            from .notes import is_users_words
            msgs: list[dict] = []
            for rec in _read_jsonl(parts_dir(self.path) / name):
                if rec.get("record") == "carry":
                    msgs += self._part_tail(str(rec.get("prev") or ""),
                                            int(rec.get("count") or 0), depth + 1)
                    continue
                if rec.get("record"):
                    continue
                m = {k: v for k, v in rec.items() if k in _MSG_KEYS and v is not None}
                if rec.get("ts") and m.get("role") in ("user", "assistant", "tool"):
                    if m.get("role") in ("assistant", "tool") or is_users_words(rec):
                        m["ts"] = rec["ts"]
                # the roll counted only the chat (system blocks are not carried):
                # read back the same kind, or the count is off
                if m.get("role") and m.get("role") != "system":
                    msgs.append(m)
            return msgs[-count:]
        except Exception:                  # noqa: BLE001 — a load never fails on this
            return []

    # ------------------------------------------------------------- the view
    @property
    def view_path(self) -> Path:
        return self.path.with_name(self.path.stem + ".view.json")

    def _tail_hash(self, offset: int) -> str:
        """A fingerprint of the bytes just before `offset` (proves the jsonl
        is still the file the view was made from)."""
        n = min(VIEW_TAIL, offset)
        with self.path.open("rb") as f:
            f.seek(offset - n)
            return hashlib.sha256(f.read(n)).hexdigest()

    def _open_view(self) -> int:
        """Take the state from the view; the byte offset to read on from
        (0 = no usable view: read the whole file)."""
        try:
            v = json.loads(self.view_path.read_text(encoding="utf-8"))
            off = int(v["offset"])
            if (v.get("v") != VIEW_VERSION or off <= 0
                    or off > self.path.stat().st_size or v.get("tail") != self._tail_hash(off)):
                return 0
            self.seq = int(v["seq"])
            self.messages = list(v["messages"])
            self.compacts = list(v.get("compacts") or [])
            self.settings = dict(v.get("settings") or {})
            self.chat_state = dict(v.get("chat_state") or {})
            self.branch_epoch = int(v.get("branch_epoch") or 0)
            self.title = str(v.get("title") or "")
            self.meta = dict(v.get("meta") or {})
            self.flags = dict(v.get("flags") or {})
            # The view IS the state at its offset — newer than any copy in the
            # finished parts. Mark head kinds seen so the cross-part fallback
            # cannot regress them.
            self._kinds_seen |= set(self._HEAD_KINDS)
            return off
        except (OSError, ValueError, KeyError, TypeError):
            self.seq, self.messages, self.compacts = 0, [], []
            self.settings, self.title, self.meta, self.flags = {}, "", {}, {}
            self.chat_state = {}
            self.branch_epoch = 0
            return 0

    def _save_view(self) -> None:
        """Write the view: the state as a full read would rebuild it now,
        and the jsonl's size at this moment."""
        try:
            off = self.path.stat().st_size
            v = {"v": VIEW_VERSION, "offset": off, "tail": self._tail_hash(off),
                 "seq": self.seq, "messages": self.messages, "compacts": self.compacts,
                 "settings": self.settings, "chat_state": self.chat_state,
                 "branch_epoch": self.branch_epoch,
                 "title": self.title, "meta": self.meta,
                 "flags": self.flags}
            tmp = self.view_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(v, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.view_path)
        except (OSError, TypeError, ValueError):
            pass                            # The view is only a shortcut

    def drop_view(self) -> None:
        try:
            self.view_path.unlink()
        except OSError:
            pass

    def in_view(self) -> dict:
        """How much of this chat the model has in front of it now: the
        messages since the last compaction, from when, and how many earlier
        parts were summarized (the whole chat stays on disk)."""
        first = next((m.get("ts") for m in self.messages if m.get("ts")), None)
        return {"messages": sum(1 for m in self.messages if m.get("role") != "system"),
                "since": first, "summarized": len(self.compacts)}

    def _apply_compact_record(self, rec: dict) -> None:
        """Replay a persisted compaction: [summary] + kept non-system tail
        after the last system prompt. Records the exact kept-count, so
        replay is deterministic without trusting a stored message list."""
        keep_n = int(rec.get("kept", 0))
        msgs = self.messages
        system = [m for m in msgs if m["role"] == "system"]
        rest = [m for m in msgs if m["role"] != "system"]
        rest = rest[-keep_n:] if keep_n else rest
        summary = {"role": "system", "content": rec.get("summary", "")}
        self.messages = ([summary] if summary["content"] else []) \
            + system + rest

    def record_compact(self, summary_content: str, kept: int,
                       dropped: int) -> dict:
        """Persist a compaction as an append-only record. The summary block
        itself is the record — replay rebuilds deterministically."""
        self.seq += 1
        rec = {"seq": self.seq, "ts": round(time.time(), 3),
               "record": "compact", "summary": summary_content,
               "kept": kept, "dropped": dropped}
        self._write(json.dumps(rec, ensure_ascii=False) + "\n")
        if self._held is None:
            # the view holds what a full read would rebuild right here (the
            # caller then sets its own live list; replay must not depend on it)
            live = self.messages
            self.messages = self._replay_compact(list(live), rec)
            self.compacts.append(_compact_brief(rec))
            self._save_view()
            self.messages = live
        return rec

    def record_title(self, title: str, by: str = "") -> None:
        """A chat's title (written by the helper model, or the main one)."""
        title = " ".join(str(title).split())[:60]
        if not title or title == getattr(self, "title", ""):
            return
        self.seq += 1
        rec = {"seq": self.seq, "ts": round(time.time(), 3), "record": "title",
               "title": title, "by": by}
        self._write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.title = title
        self._head_dirty.add("title")

    @property
    def id(self) -> str:
        """The chat's id: written in the file when it was made; a chat from
        before ids has the one its first file name gives (chat_id), written
        the first time it is opened (ensure_meta)."""
        return str(self.meta.get("id") or legacy_id(self.path.name))

    def native_usage(self) -> dict:
        """Native provider totals across every raw part, including compacted turns.

        No provider usage means zero calls, not an estimate; omitted cache fields
        remain None so resumed synthetic sessions cannot become cache hits.
        """
        from .usage_stats import add_native_usage, new_native_usage
        total = new_native_usage()
        for record in self._records():
            if record.get("role") != "assistant":
                continue
            parts = record.get("usage_parts")
            if isinstance(parts, list):
                for usage in parts:
                    if isinstance(usage, dict):
                        add_native_usage(total, usage)
            elif record.get("usage"):
                add_native_usage(total, record["usage"])
        return total

    def ensure_meta(self, parent: str = "", forked_at: int = 0) -> None:
        """Write the chat's own record if it has none yet."""
        if self.meta:
            return
        has = self._held is None and self.path.exists() and self.path.stat().st_size > 0
        reserved_id, self._reserved_id = self._reserved_id, None
        cid = legacy_id(self.path.name) if has else reserved_id or new_id(self.path.parent)
        self.meta = {"id": cid, "created": round(time.time(), 3),
                     "parent": parent or None, "forked_at": forked_at or None}
        self._head_dirty.add("meta")
        self.seq += 1
        rec = {"seq": self.seq, "ts": round(time.time(), 3), "record": "meta", **self.meta}
        self._write(json.dumps(rec, ensure_ascii=False) + "\n")

    def record_command(self, line: str, text: str, markdown: bool = False,
                       review: bool = False) -> None:
        """A typed command and what it answered: kept for a reopened chat to show,
        never read by the model. It takes two places in the order (line, answer)."""
        if self._held is None and not self.path.exists():
            return                          # The command removed the chat itself
        from .receipts import _scrub
        from .secrets_guard import scrub_secrets
        self.seq += 2
        self._write(json.dumps({"seq": self.seq - 1, "ts": round(time.time(), 3), "record": "command",
                                "line": _scrub(scrub_secrets(line))[:2_000],
                                "text": _scrub(scrub_secrets(text))[:20_000],
                                **({"markdown": True} if markdown else {}),
                                **({"review": True} if review else {})},
                               ensure_ascii=False) + "\n")

    def record_flags(self, **flags) -> None:
        """pinned / archived, and `copy`: the separate git copy this chat works
        in, by name (the newest record wins on load)."""
        flags = {k: str(v or "") if k == "copy" else bool(v) for k, v in flags.items()}
        if all((self.flags.get(k) or type(v)()) == v for k, v in flags.items()):
            return
        self.seq += 1
        rec = {"seq": self.seq, "ts": round(time.time(), 3), "record": "flags", "flags": flags}
        self._write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.flags.update(flags)
        self._head_dirty.add("flags")

    def record_settings(self, settings: dict) -> None:
        """Remember what this session now runs with (append-only; the
        newest record wins on load). No-op when nothing changed."""
        if settings == self.settings:
            return
        self.seq += 1
        rec = {"seq": self.seq, "ts": round(time.time(), 3),
               "record": "settings", "settings": settings}
        self._write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.settings = dict(settings)
        self._head_dirty.add("settings")

    def record_chat_state(self, patch: dict) -> None:
        """Chat-lived state (mode, allowances, nos) — merged into the
        current state and written as a `chatstate` record; the newest
        record wins on load. The record is stamped (`stated_ts`) so the
        TTL check can age the allowances later."""
        if not isinstance(patch, dict) or not patch:
            return
        old = {k: v for k, v in (self.chat_state or {}).items()
               if k != "stated_ts"}
        new = dict(old)
        new.update(patch)
        if new == old:
            return
        self.chat_state = {**new, "stated_ts": time.time()}
        self._head_dirty.add("chatstate")
        self.seq += 1
        rec = {"seq": self.seq, "ts": round(time.time(), 3),
               "record": "chatstate", "state": self.chat_state}
        self._write(json.dumps(rec, ensure_ascii=False) + "\n")

    # ------------------------------------------------------------------ write
    def hold(self) -> None:
        """Keep this chat's lines in memory until the user says something."""
        if self._held is None:
            self._held = []

    @property
    def held(self) -> bool:
        return self._held is not None

    def _flush(self) -> None:
        lines, self._held = self._held or [], None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for ln in lines:
            self._write(ln)
        _release_lazy_reservation(self)

    def _write(self, line: str) -> None:
        if self._held is not None:
            self._held.append(line)
            return
        try:
            before = self.path.stat().st_size if self.path.exists() else 0
        except OSError:
            before = None
        if self._size is not None and before is not None and before != self._size:
            self.other_writer = True        # Someone else appended since our last write
        self._size = locked_append(self.path, line)

    def append(self, role: str, **kw) -> dict:
        if self._held is not None and role == "user" and kw.get("by") != "aura":
            self._flush()                    # The first real message: the chat exists now
        self.seq += 1
        rec = {"seq": self.seq, "ts": round(time.time(), 3), "role": role, **kw}
        # a tool's output is work, not memory: the chat file keeps which tool,
        # whether it worked (its error lines) and how it started — the full
        # output stays in the live view for the current work only
        on_disk = rec
        if role == "tool" and isinstance(rec.get("content"), str) \
                and len(rec["content"]) > TOOL_KEEP_CHARS:
            on_disk = {**rec, "content": short_tool_output(rec["content"]),
                       "full_chars": len(rec["content"])}
        self._write(json.dumps(on_disk, ensure_ascii=False) + "\n")
        msg = {k: v for k, v in rec.items()
               if k in _MSG_KEYS and v is not None}
        if role == "user" and kw.get("by") == "user":
            msg["ts"] = rec["ts"]           # When it arrived (notes.for_wire stamps it)
        elif role in ("assistant", "tool"):
            msg["ts"] = rec["ts"]           # Read-back timestamps; tool calls join results here
        self.messages.append(msg)
        return rec

    def note(self, content, **kw) -> dict:
        """Aura's own note to the model: labelled, and stored as Aura's — never
        mixed up with what the user typed.
        """
        from .notes import aura_note
        return self.append("user", content=aura_note(content), by="aura", **kw)

    # ------------------------------------------------------------------ meta
    def last_user_task(self) -> str:
        # The user's own words — never one of Aura's notes
        from .notes import is_users_words, users_words
        for m in reversed(self.messages):
            if is_users_words(m):
                c = m.get("content")
                if isinstance(c, list):          # Text + pasted images
                    return " ".join(p.get("text", "") for p in c
                                    if isinstance(p, dict) and p.get("type") == "text")
                return users_words(m) if str(c).startswith(
                    ("[STEER]", "[ASK]", "[CHANGE]", "[LATER]", "(typed by the user)")) else str(c)
        return ""

    def stats(self) -> dict:
        roles = {}
        for m in self.messages:
            roles[m["role"]] = roles.get(m["role"], 0) + 1
        return {"file": self.path.name, "messages": len(self.messages),
                "seq": self.seq, **roles}

    # ------------------------------------------------- time travel ----
    @property
    def parts_dir(self) -> Path:
        from .chat_parts import parts_dir
        return parts_dir(self.path)

    def _records(self) -> list[dict]:
        """Every record of the chat, oldest first: the finished parts, then
        this file."""
        out = []
        from .chat_parts import _read_jsonl, part_files
        for f in part_files(self.path):
            out += _read_jsonl(f)
        if not self.path.exists():
            return out
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    @staticmethod
    def _records_are_seq_ordered(records: list[dict]) -> bool:
        """Whether the normal replay early-exit is safe for this file chain."""
        previous = 0
        for rec in records:
            current = int(rec.get("seq") or 0)
            if current < previous:
                return False
            previous = current
        return True

    def state_at_seq(self, seq: int, *, preserve_history: bool = False) -> dict:
        """Full-state restore: rebuild (messages, seq, compacts) from the jsonl
        prefix up to and including `seq`. Pure replay — identical logic to
        _load, bounded by seq. `preserve_history` retains older raw messages
        without applying compaction to the user-visible projection.
        """
        messages: list[dict] = []
        compacts: list[dict] = []
        max_seq = 0
        settings: dict = {}
        chat_state: dict = {}
        records = self._records()
        ordered = self._records_are_seq_ordered(records)
        for rec in records:
            r_seq = rec.get("seq", 0)
            if r_seq > seq:
                if ordered:
                    break
                # Late head records may precede lower-seq replacement records.
                continue
            max_seq = max(max_seq, r_seq)
            # Legacy physical carry rows repeat a projection, not a new event.
            if rec.get("carried"):
                continue
            if rec.get("record") == "settings":
                settings = rec.get("settings") or {}
                continue
            if rec.get("record") == "chatstate":
                chat_state = rec.get("state") or {}
                continue
            if rec.get("record") == "compact":
                compacts.append(rec)
                if not preserve_history:
                    messages = self._replay_compact(messages, rec)
                continue
            # the same keys a normal load keeps — `by` too, so after a rewind
            # Aura's notes are still told apart from the user's words
            msg = {k: v for k, v in rec.items() if k in _MSG_KEYS and v is not None}
            if rec.get("ts") and msg.get("role") in ("user", "assistant", "tool"):
                from .notes import is_users_words
                if msg.get("role") in ("assistant", "tool") or is_users_words(rec):
                    msg["ts"] = rec["ts"]
            if msg.get("role"):
                messages.append(msg)
        return {"messages": messages, "seq": max_seq, "compacts": compacts,
                "settings": settings, "chat_state": chat_state}

    @staticmethod
    def _replay_compact(messages: list[dict], rec: dict) -> list[dict]:
        keep_n = int(rec.get("kept", 0))
        system = [m for m in messages if m["role"] == "system"]
        rest = [m for m in messages if m["role"] != "system"]
        rest = rest[-keep_n:] if keep_n else rest
        summary = {"role": "system", "content": rec.get("summary", "")}
        return ([summary] if summary["content"] else []) + system + rest

    def restore(self, seq: int) -> str:
        """Rewind the LIVE session to `seq`. The truncated tail is kept as a
        snapshot file (never destroyed); the jsonl is rewritten with the
        prefix; in-memory state is rebuilt. Returns the snapshot ref.
        """
        seq = max(0, int(seq))
        # snapshot the full current file first (the tail is never destroyed)
        snap_dir = self.path.parent / ".checkpoints"
        snap_dir.mkdir(exist_ok=True)
        snap = snap_dir / (f"{self.path.stem}-pre-rewind-"
                           f"{time.strftime('%H%M%S')}.jsonl")
        records = self._records()
        if self.path.exists():
            n = 1
            while True:
                try:
                    with self.path.open("rb") as src, snap.open("xb") as dst:
                        shutil.copyfileobj(src, dst)
                    shutil.copystat(self.path, snap)
                    break
                except FileExistsError:
                    snap = snap_dir / (f"{self.path.stem}-pre-rewind-"
                                       f"{time.strftime('%H%M%S')}-{n:02d}.jsonl")
                    n += 1
        state = self.state_at_seq(seq)
        self.drop_view()                    # The file is rewritten.
        from .chat_parts import part_files
        current_records = []
        for line in (self.path.read_text(encoding="utf-8").splitlines()
                     if self.path.exists() else []):
            try:
                current_records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        project_current = False
        if part_files(self.path):
            first_here = next((int(r.get("seq") or 0) for r in current_records
                               if r.get("seq")), 0)
            if seq < first_here:
                # Back into an earlier part: preserve all parts with the snapshot.
                shutil.move(str(self.parts_dir), str(snap.with_suffix(".parts")))
                self.part = 1
            else:
                # Completed files stay authoritative; rewrite only this part.
                records = current_records
                project_current = True
        with self.path.open("w", encoding="utf-8") as f:
            for rec in records:
                if rec.get("seq", 0) > seq:
                    continue
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            for rec in records:             # The chat's own records stay
                if rec.get("seq", 0) > seq and rec.get("record") in ("meta", "flags", "title"):
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if project_current:
            restored = Session(self.path)
            self.messages = restored.messages
            self.seq = restored.seq
            self.compacts = restored.compacts
            self.settings = restored.settings
            self.chat_state = restored.chat_state
        else:
            self.messages = state["messages"]
            self.seq = state["seq"]
            self.compacts = state["compacts"]
            self.settings = state["settings"]
            self.chat_state = state["chat_state"]
        # A durable generation distinguishes a replacement branch when its
        # message sequence ids reuse the abandoned branch's identities.
        next_epoch = self.branch_epoch + 1
        self.seq += 1
        self._write(json.dumps({"seq": self.seq, "ts": round(time.time(), 3),
                                "record": "branch", "epoch": next_epoch},
                               ensure_ascii=False) + "\n")
        self.branch_epoch = next_epoch
        self._head_dirty.add("branch")
        return str(snap)

    def roll_part(self, keep: list[dict], note: bool = True) -> dict | None:
        """This part is full: move it into the parts folder unchanged and start
        the next one with the chat's own records, the code-made start note and
        `keep` (the last exchange, word for word). Returns the finished part's
        master entry, or None when there is nothing to roll."""
        if self._held is not None or not self.path.exists():
            return None
        from . import chat_parts as CP
        info = CP.roll(self.path)
        self.drop_view()
        self._size = None
        now = round(time.time(), 3)
        # Head records travel only when the kind changed during the finished
        # part (dedup); the loader takes absent kinds from the finished parts,
        # so newest-wins is unchanged.
        ordered = (
            (("meta", lambda: {"record": "meta", **self.meta})
             if self.meta else None),
            (("title", lambda: {"record": "title", "title": self.title})
             if self.title else None),
            (("settings", lambda: {"record": "settings", "settings": self.settings})
             if self.settings else None),
            (("flags", lambda: {"record": "flags", "flags": self.flags})
             if self.flags else None),
            (("chatstate", lambda: {"record": "chatstate", "state": self.chat_state})
             if self.chat_state else None),
            (("branch", lambda: {"record": "branch", "epoch": self.branch_epoch})
             if self.branch_epoch else None),
        )
        lines = []
        for entry in ordered:
            if entry is None:
                continue
            kind, mk = entry
            if kind not in self._head_dirty:
                continue
            rec = mk()
            rec["_kind"] = kind
            lines.append(rec)
        for rec in lines:
            kind = rec.pop("_kind")
            self.seq += 1
            out = {"seq": self.seq, "ts": now, **rec}
            self._write(json.dumps(out, ensure_ascii=False) + "\n")
        self.seq += 1
        self._write(json.dumps({"seq": self.seq, "ts": now,
                                "record": "part", "n": info["part"] + 1,
                                "prev": info["file"].name},
                               ensure_ascii=False) + "\n")
        self._head_dirty.clear()
        self.part = info["part"] + 1
        # Aura's main prompt (the first system message) goes INTO the new file,
        # so a chat reopened later still has it (before: only in memory — a
        # resumed chat ran without its rules). The per-turn blocks (scope,
        # habits) are not kept: the next turn adds fresh ones.
        main = next((m for m in self.messages if m.get("role") == "system"), None)
        self.messages = []
        if main is not None:
            self.seq += 1
            self._write(json.dumps({"seq": self.seq, "ts": now, "role": "system",
                                    "content": main.get("content")},
                                   ensure_ascii=False) + "\n")
            self.messages.append({"role": "system", "content": main.get("content")})
        if note:
            self.note(CP.start_note(self.path, info["part"]))
        # what the model still sees is NOT copied into the new file: one line
        # points at the end of the finished part, and a resume reads those
        # messages from there (a big model's view could be ~250k tokens —
        # copied into every new part it made the files several times bigger)
        keep = [m for m in keep if m.get("role")]
        if keep:
            self.seq += 1
            self._write(json.dumps({"seq": self.seq, "ts": now, "record": "carry",
                                    "prev": info["file"].name, "count": len(keep)},
                                   ensure_ascii=False) + "\n")
            self.messages += [{k: v for k, v in m.items() if k in _MSG_KEYS or k == "ts"}
                              for m in keep]
        self.compacts = []
        return info["master"]

    def fork(self, seq: int, sessions_dir: Path | None = None,
             label: str = "fork") -> "Session":
        """Branch this session at `seq` into a NEW session file. The original is
        untouched; the branch starts with the prefix state.
        """
        state = self.state_at_seq(seq)
        dest_dir = sessions_dir or self.path.parent
        ts, n = time.strftime("%Y%m%d-%H%M%S"), 0
        while True:                        # Two copies in one second are two files
            path = dest_dir / f"{ts}{f'-{n:02d}' if n else ''}-{slugify(label)}.jsonl"
            try:
                path.touch(exist_ok=False)
                break
            except FileExistsError:
                n += 1
        branch = Session(path)
        records = self._records()
        ordered = self._records_are_seq_ordered(records)
        with branch.path.open("w", encoding="utf-8") as f:
            for rec in records:
                if rec.get("seq", 0) > seq:
                    if ordered:
                        break
                    continue
                if rec.get("record") in ("meta", "flags", "title"):
                    continue               # The parent's id, pins and title stay its own
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        branch.messages = state["messages"]
        branch.seq = state["seq"]
        branch.compacts = state["compacts"]
        branch.settings = state["settings"]
        branch.ensure_meta(parent=self.id, forked_at=seq)
        if self.title:
            branch.record_title(f"{self.title} (fork)", by="fork")
        if self.flags.get("copy"):         # It goes on where this chat works
            branch.record_flags(copy=self.flags["copy"])
        return branch


def new_session(sessions_dir: Path, task: str, lazy: bool = False) -> Session:
    ts = time.strftime("%Y%m%d-%H%M%S")
    with _LAZY_PATH_LOCK:
        if lazy:
            n = 0
            while True:
                prefix = ts if n == 0 else f"{ts}-{n:02d}"
                path = sessions_dir / f"{prefix}-{slugify(task)}.jsonl"
                n += 1
                if path.exists() or path in _LAZY_PATHS:
                    continue
                path_reservation = _try_file_reservation(
                    _path_reservation(sessions_dir, path))
                if path_reservation is None:
                    continue
                id_reservation = None
                try:
                    if path.exists():
                        path_reservation.close()
                        continue
                    s = Session(path)
                    cid, id_reservation = _reserve_id(sessions_dir)
                    s._reserved_id = cid
                    _LAZY_PATHS.add(path)
                    s._lazy_finalizer = weakref.finalize(
                        s, _discard_lazy_reservation, path,
                        (path_reservation, id_reservation))
                    s.hold()
                except Exception:
                    _LAZY_PATHS.discard(path)
                    path_reservation.close()
                    if id_reservation is not None:
                        id_reservation.close()
                    raise
                break
        else:
            s = Session(sessions_dir / f"{ts}-{slugify(task)}.jsonl")
            n = 1
            while s.path.exists() or s.path in _LAZY_PATHS:
                s = Session(sessions_dir / f"{ts}-{n:02d}-{slugify(task)}.jsonl")
                n += 1
            s.path.touch()
    try:
        s.ensure_meta()
    except Exception:
        if lazy:
            _release_lazy_reservation(s)
        raise
    return s


def latest_session(sessions_dir: Path) -> Session | None:
    if not sessions_dir.exists():
        return None
    files = sorted(sessions_dir.glob("*.jsonl"))
    return Session(files[-1]) if files else None
