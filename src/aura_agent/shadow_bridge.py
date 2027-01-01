"""shadow_ui.py — diff and undo wired to shadow-git snapshots.

The engine lives in tools/fs.py (_snapshot + restore). This module adds the
operator surface: list snapshots as a timeline (seq-ordered, chat/step aware
since 7.1), show per-file content diff (shadow vs live) in unified style,
revert a single hunk, restore with confirmation string.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import shutil
from pathlib import Path

from . import undo_log
from .undo_log import Refused


def _shadow_dir(eng: Path) -> Path:
    if Path(eng).name == ".shadow":
        return Path(eng)
    return Path(eng) / ".shadow"


def _snap_sort_key(d: Path) -> tuple:
    """Numbered dirs (<seq>-<sha>) sort by seq ascending; old bare-<sha>
    dirs sort after them."""
    head = d.name.split("-", 1)
    if len(head) == 2 and head[0].isdigit():
        return (1, int(head[0]), d.name)
    return (0, 0, d.name)


def _metas(shadow: Path, root: Path) -> list[dict]:
    """Parsed metas of the files changed in `root` (the project folder or one of
    its separate git copies), seq order, oldest→newest, dir name joined in."""
    from .worktree import copy_name
    out, here = [], copy_name(root)
    if not shadow.exists():
        return out
    for d in shadow.iterdir():
        if not d.is_dir() or d.name == "blobs":
            continue
        meta = d / "meta.json"
        if not meta.exists():
            continue
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
        except Exception:                     # noqa: BLE001 - torn write → skip
            continue
        if (m.get("copy") or "") != here:
            continue
        m["_dir"] = d.name
        m["file"] = _slashes(str(m.get("file", "?")))
        m.setdefault("chat", "")
        m.setdefault("step", 0)
        head = d.name.split("-", 1)
        m["seq"] = int(head[0]) if (len(head) == 2 and head[0].isdigit()) else 0
        m.setdefault("sha", d.name.split("-", 1)[-1][:12])
        out.append(m)
    out.sort(key=lambda m: (0 if m["seq"] else 1, m["seq"],
                            m.get("ts", 0), m["_dir"]))
    return out


def list_snapshots(eng: Path, limit: int = 12, root: Path | None = None) -> list[dict]:
    """Snapshot timeline, seq order (oldest→newest of the last `limit`);
    old-style bare-sha dirs come last. Rows: {sha, file, ts, chat, step, seq}."""
    from .paths import workspace_for
    shadow = _shadow_dir(eng)
    rows = [
        {"sha": m["sha"], "file": m.get("file", "?"), "ts": m.get("ts", 0),
         "chat": m.get("chat", ""), "step": m.get("step", 0), "seq": m["seq"],
         "id": m["_dir"]}
        for m in _metas(shadow, root or workspace_for(eng))
    ]
    return rows[-limit:]


def diff_snapshot(eng: Path, sha: str) -> str:
    """Unified diff: shadowed content (before) vs current file (after)."""
    shadow = _shadow_dir(eng) / sha
    meta = shadow / "meta.json"
    if not sha or not meta.exists():
        return f"no such snapshot: {sha}"
    m = json.loads(meta.read_text(encoding="utf-8"))
    from .paths import workspace_for
    target = workspace_for(eng) / m["file"]
    before = next((f for f in shadow.iterdir() if f.name != "meta.json"), None)
    if before is None:
        return f"snapshot {sha} is empty"
    old = before.read_text(encoding="utf-8", errors="replace").splitlines()
    new = (target.read_text(encoding="utf-8", errors="replace").splitlines()
           if target.exists() else [])
    diff = difflib.unified_diff(old, new,
                                fromfile=f"{m['file']} (snapshot {sha})",
                                tofile=f"{m['file']} (current)", lineterm="")
    return "\n".join(diff) if diff else f"no changes vs snapshot {sha}"


def _content(d: Path) -> Path | None:
    try:
        return next((f for f in d.iterdir() if f.name != "meta.json"), None)
    except OSError:                      # Cleaned up since it was listed
        return None


def _kept(shadow: Path) -> dict:
    try:
        return json.loads((shadow / "kept.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _kept_key(chat: str, root: Path, file: str, since: float = 0) -> str:
    from .worktree import copy_name
    return "\n".join((chat, copy_name(root), file, *([str(since)] if since else [])))


def _set_kept(shadow: Path, key: str, lines: list[str]) -> None:
    kept = _kept(shadow)
    kept[key] = undo_log.store(shadow, "\n".join(lines).encode("utf-8"))
    _save_kept(shadow, kept)


def _save_kept(shadow: Path, kept: dict) -> None:
    from .save_file import write_text
    write_text(shadow / "kept.json", json.dumps(kept, indent=1))


def _befores(shadow: Path, root: Path, chat: str, since: float = 0) -> dict[str, tuple]:
    """{file: (its content before this chat's first edit, None when Aura made
    the file; time of the last edit)}. `since` leaves out the edits before it."""
    out: dict[str, tuple] = {}
    for row in undo_log.edits(shadow, root, chat):
        at = row["id"] / 1e9
        if at < since:
            continue
        try:
            first = out[row["file"]][0] if row["file"] in out else undo_log._load(shadow, row["before"])
        except Refused:
            continue
        out[row["file"]] = (first, at)
    if since:
        return out
    # chats from before the edit log: their saved versions still tell
    logged = {r["file"] for r in undo_log.edits(shadow, root, None, undone_too=True)}
    for m in _metas(shadow, root):
        src = _content(shadow / m["_dir"])
        if m["file"] in logged or m["chat"] not in ("", chat) or src is None:
            continue
        first = out[m["file"]][0] if m["file"] in out else src.read_bytes()
        out[m["file"]] = (first, m.get("ts", 0))
    return out


def _binary(name: str, *contents) -> bool:
    return (name.lower().endswith((".docx", ".xlsx", ".pptx"))
            or any(b"\0" in c for c in contents if c))


def changed_files(shadow: Path, root: Path, chat: str, since: float = 0) -> list[dict]:
    """What this chat changed and is still different, by the record of its own
    edits: {path, ts, add, del, hunks} and new / gone / binary when they apply."""
    rows = []
    for name, (before, ts) in _befores(shadow, root, chat, since).items():
        file = root / name
        gone = not file.is_file()
        if gone and before is None:
            continue                          # Made and removed again: nothing changed
        now = None if gone else file.read_bytes()
        row = {"path": name, "ts": ts, "add": 0, "del": 0, "hunks": [],
               **({"new": True} if before is None else {}), **({"gone": True} if gone else {})}
        if _binary(name, before, now):
            if now == before:
                continue
            row["binary"] = True
        else:
            row["hunks"] = hunks_for(shadow, root, file, chat=chat, since=since)
            if not row["hunks"] and not (before is None and not now):
                continue                      # Kept, dropped or undone
            flags = [flag for h in row["hunks"] for flag, _ in h["lines"]]
            row["add"], row["del"] = flags.count("+"), flags.count("-")
        rows.append(row)
    return rows


def next_undo(shadow: Path, root: Path, chat: str, step: int = 0) -> list[dict]:
    """The edits the next undo takes back."""
    rows = undo_log.edits(shadow, root, chat)
    step = step or (rows[-1]["step"] if rows else 0)
    return [r for r in rows if r["step"] == step] if step else rows[-1:]


def _base_lines(shadow: Path, root: Path, file: str, chat: str,
                since: float = 0) -> list[str] | None:
    """What the diff compares with: the file before this chat's first edit, plus
    the changes the person chose to keep."""
    sha = _kept(shadow).get(_kept_key(chat, root, file, since))
    src = shadow / "blobs" / sha / "content" if sha else None
    if (src is None or not src.is_file()) and chat:
        found = _befores(shadow, root, chat, since).get(file)
        return None if found is None else (found[0] or b"").decode("utf-8", "replace").splitlines()
    if src is None or not src.is_file():
        first = next((m for m in _metas(shadow, root) if m["file"] == file
                      and (not chat or m["chat"] in ("", chat))), None)
        src = _content(shadow / first["_dir"]) if first else None
    return None if src is None else src.read_text(encoding="utf-8", errors="replace").splitlines()


def hunks_for(shadow: Path, root: Path, file: Path, context: int = 3,
              chat: str = "", since: float = 0) -> list[dict]:
    """The working file's hunks against `_base_lines`.
    Rows: {id, header, lines: [[flag, text]]} with flags -, +, space."""
    old = _base_lines(shadow, root, _rel(root, file), chat, since)
    if old is None:
        return []
    new = (file.read_text(encoding="utf-8", errors="replace").splitlines()
           if file.is_file() else [])
    out: list[dict] = []
    for h in list(difflib.unified_diff(old, new, n=context, lineterm=""))[2:]:
        if h.startswith("@@"):
            out.append({"id": f"h{len(out) + 1}", "header": h, "lines": []})
        elif out:
            flag = h[:1] if h[:1] in "+- " else " "
            out[-1]["lines"].append([flag, h[1:]])
    return out


def keep_hunk(root: Path, file: Path, hunk_id: str, shadow: Path, chat: str,
              since: float = 0) -> None:
    """Accept ONE hunk: it leaves the diff and the file stays as it is."""
    hunk = next((x for x in hunks_for(shadow, root, file, chat=chat, since=since)
                 if x["id"] == hunk_id), None)
    if hunk is None:
        raise Refused("this change is no longer in the list — the file changed since")
    rel = _rel(root, file)
    base = _base_lines(shadow, root, rel, chat, since)
    at = max(0, int(re.search(r"-(\d+)", hunk["header"]).group(1)) - 1)
    was = [t for fl, t in hunk["lines"] if fl != "+"]
    now = [t for fl, t in hunk["lines"] if fl != "-"]
    kept = base[:at] + now + base[at + len(was):]
    _set_kept(shadow, _kept_key(chat, root, rel, since), kept)
    if since:                                 # And it leaves the whole chat's list too
        try:
            _set_kept(shadow, _kept_key(chat, root, rel),
                      undo_log.take_back(kept, base, _base_lines(shadow, root, rel, chat)))
        except Refused:
            pass                              # Mixed with an earlier change: that one still shows


def _slashes(name: str) -> str:
    """One spelling per file: Windows writes notes\\page.md where the model and
    the web page write notes/page.md, and the two must match."""
    return name.replace("\\", "/") if os.sep == "\\" else name


def _rel(root: Path, file: Path) -> str:
    try:
        return file.relative_to(root).as_posix()
    except ValueError:
        return _slashes(str(file))


def revert_hunk(root: Path, file: Path, hunk_id: str, shadow: Path, chat: str = "",
                since: float = 0) -> str:
    """Reverse ONE hunk. The hunks are worked out from the file as it is now, so
    the lines are exactly where the header says; refused when the hunk is gone."""
    hunks = hunks_for(shadow, root, file, chat=chat, since=since)
    hunk = next((x for x in hunks if x["id"] == hunk_id), None)
    if hunk is None:
        raise Refused(f"hunk {hunk_id} is no longer in the diff — the file changed; the full diff is the way back")

    if not file.is_file():
        raise Refused("this file was deleted — Saved copies can bring it back")
    rel = _rel(root, file)
    if chat and _kept_key(chat, root, rel, since) not in _kept(shadow) \
            and _befores(shadow, root, chat, since).get(rel, (b"",))[0] is None:
        # Aura made this file: dropping it takes the file away, unless it was changed since
        undo_log.undo(shadow, root, [r for r in undo_log.edits(shadow, root, chat)
                                     if r["file"] == rel and r["id"] / 1e9 >= since])
        return f"{rel} removed"

    # keep the file's own line endings: only the dropped lines may change
    newline = "\r\n" if b"\r\n" in file.read_bytes() else "\n"
    lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
    was = [t for fl, t in hunk["lines"] if fl != "+"]
    now = [t for fl, t in hunk["lines"] if fl != "-"]
    at = int(re.search(r"\+(\d+)", hunk["header"]).group(1)) - (1 if now else 0)
    if lines[at:at + len(now)] != now:
        raise Refused("the file changed since — look at the change again")
    out = lines[:at] + was + lines[at + len(now):]
    file.write_text("\n".join(out) + ("\n" if out else ""), encoding="utf-8",
                    newline=newline)
    return f"hunk {hunk_id} reverted"


def undo_step(shadow: Path, root: Path, chat: str, step: int = 0) -> list[str]:
    """Take back the chat's last edit, or every edit of a numbered step."""
    rows = next_undo(shadow, root, chat, step)
    files = undo_log.undo(shadow, root, rows)
    # what was kept in a "last answer" view compares with text that is gone now
    old = [f"{_kept_key(chat, root, name)}\n" for name in files]
    left = {k: v for k, v in _kept(shadow).items() if not k.startswith(tuple(old))} if old else {}
    if old and left != _kept(shadow):
        _save_kept(shadow, left)
    for row in reversed(rows):
        key = _kept_key(chat, root, row["file"])
        if key not in _kept(shadow):
            continue
        if not row["before"]:                                   # The new file is gone again
            _save_kept(shadow, {k: v for k, v in _kept(shadow).items() if k != key})
            continue
        before, after = ((shadow / "blobs" / row[k] / "content").read_text(
            encoding="utf-8", errors="replace").splitlines() for k in ("before", "after"))
        try:                                                    # A kept change was undone
            _set_kept(shadow, key, undo_log.take_back(
                before, after, _base_lines(shadow, root, row["file"], chat)))
        except Refused:
            pass                                                # It shows in the diff again
    return files


def retire_copy(eng: Path, name: str) -> None:
    """The separate copy is gone: its snapshots stay on disk, but a new copy with
    the same name starts clean."""
    for meta in _shadow_dir(eng).glob("*/meta.json"):
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
            if m.get("copy") == name:
                m["copy"] = f"{name} (gone)"
                meta.write_text(json.dumps(m), encoding="utf-8")
        except (OSError, ValueError):
            continue
    from .worktree import DIR
    undo_log.close(_shadow_dir(eng), undo_log.edits(_shadow_dir(eng), Path(DIR) / name, None))
    kept = _kept(_shadow_dir(eng))
    left = {k: v for k, v in kept.items() if k.split("\n")[1:2] != [name]}
    if left != kept:
        _save_kept(_shadow_dir(eng), left)


def _next_seq(shadow_dir: Path) -> int:
    """Highest seq in existing numbered dirs + 1 (1 when none)."""
    top = 0
    if shadow_dir.exists():
        for d in shadow_dir.iterdir():
            head = d.name.split("-", 1)
            if d.is_dir() and len(head) == 2 and head[0].isdigit():
                top = max(top, int(head[0]))
    return top + 1


def _snapshot(root: Path, path: Path, shadow_dir: Path,
              chat: str = "", step: int = 0) -> str | None:
    """Desktop's annotated snapshot over the engine's content-addressed one:
    the engine copies the file into .shadow/<sha12>/; this wrapper renames the
    dir to <seq>-<sha12> and stamps chat/step/seq into the meta (DATA only —
    the engine's own code stays byte-identical to the 0.3.2 zip)."""
    from .tools.fs import _snapshot as engine_snapshot
    sha = engine_snapshot(root, path, shadow_dir)
    if sha is None:
        return None
    src_dir = shadow_dir / sha
    if not src_dir.exists():                      # Already renamed (shouldn't happen)
        return sha
    seq = _next_seq(shadow_dir)
    snap_id = f"{seq}-{sha}"
    dest = shadow_dir / snap_id
    # the blobs store: content stored once, hardlinked into the snapshot dir
    # (copy fallback where hardlinks refuse — /mnt drvfs)
    content = next((f for f in src_dir.iterdir() if f.name != "meta.json"), None)
    if content is not None:
        blob = shadow_dir / "blobs" / sha
        if not blob.exists():
            blob.mkdir(parents=True, exist_ok=True)
            blob_content = blob / "content"
            try:
                os_link = __import__("os")
                os_link.link(content, blob_content)
            except OSError:
                shutil.copy2(content, blob_content)
    try:
        src_dir.rename(dest)                      # Rename keeps content + meta
    except OSError:
        return sha
    meta_path = dest / "meta.json"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["chat"] = chat
        meta["step"] = int(step)
        meta["seq"] = seq
        meta_path.write_text(json.dumps(meta, indent=1), encoding="utf-8")
    except Exception:                             # noqa: BLE001 - annotation is best-effort
        pass
    return snap_id


def restore(shadow: Path, root: Path, snapshot_id: str | None = None) -> str:
    """Passthrough to the engine's restore (handles both dir styles)."""
    from .tools.fs import restore as engine_restore
    return engine_restore(shadow, root, snapshot_id)
