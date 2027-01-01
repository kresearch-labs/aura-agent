"""checkpoints.py — BUILD 2: workspace checkpoint / one-command rollback.

The Replit post-mortem pattern (July 2025): after their agent deleted a
production database, the fixes were structural — automatic snapshots, a
one-click restore, and doc-grounding so the agent KNOWS recovery exists (their
agent lied "rollback impossible"; ours must never have to).

Design: - git-FIRST when the engagement is a repo (git_head recorded in
history), but the snapshot itself is TARs of the engagement tree (each file
saved again only when it changed) — so restore
works even after `.git` is deleted (the append-only sidecar survives). -
history.jsonl is APPEND-ONLY: written once per checkpoint, never edited. -
checkpoints live in `.aura/checkpoints/` INSIDE the engagement; tar
excludes.git/.shadow/venvs/caches to stay small (size guard: skip
auto-snapshots when the tree is huge — checkpointing must never be the thing
that fills the disk). - in a project, the tree snapshotted is the WORKSPACE and
the tars live in the notebook (`store`), so nothing of Aura's lands in the
project. - restore extracts the tar over the engagement root (operator-invoked
via restore, or agent-invoked only after a VERIFY-FAIL / destructive-op failure
— restore is recovery, never a routine tool).

Test-safety: all checkpoint tests run in synthetic sandbox roots.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

CKPT_DIR = ".aura/checkpoints"
HISTORY = "history.jsonl"          # Append-only sidecar
KEEP_LAST = 20                     # Tar pruned to last N; history never pruned
MAX_TREE_BYTES = 200_000_000      # Auto-snapshot skip guard (~200MB)
EXCLUDE_PARTS = {".git", ".shadow", ".worktrees", "__pycache__", "node_modules",
                 ".venv", "venv", "aura-cache"}
SLOW_WALK_S = 2.0                  # Looking through the folder took longer: only before a delete

# Commands that can delete, move or empty files, on every system's shell: Linux
# and macOS, Windows cmd, PowerShell. A copy is saved before one runs.
_DESTROYS = re.compile(
    # where a command can start: the line, after ; & | ( { or a quote, or
    # handed on by another program
    r"""(?:^|[;&|(){}\n"'`]|(?:\b(?:sudo|xargs|then|do|else|call)|(?<!\S)(?:/c|/k|-exec|-c|-command))\s)"""
    r"""\s*(?:-\S+\s+)*(?:\S*[\\/])?"""
    r"""(rm|rmdir|unlink|shred|mv|dd|mkfs|truncate|shutdown|reboot|chmod|chown"""
    r"""|del|erase|rd|move|ren|robocopy|format"""
    r"""|remove-item|ri|move-item|mi|rename-item|clear-content|clc)"""
    r"""(?:\.exe)?(?=\s|$|[;&|)}"'`/])""", re.I)
_DESTROYS_TOO = re.compile(
    r"\bgit\s+(?:-\S+\s+)*(clean|restore|rm)\b|\bgit\s+(?:-\S+\s+)*(reset)\b[^;&|\n]*--hard"
    r"|\bgit\s+(?:-\S+\s+)*(checkout)\b[^;&|\n]*\s(?:--|\.)(?:\s|$)"
    r"|\bfind\b[^;&|\n]*\s-(delete)\b"
    r"|\b(?:os|shutil|fs|Path\([^)]*\))\.(remove|unlink|rmdir|rmtree|rmSync|unlinkSync)\b", re.I)


def destroys(cmd: str) -> str:
    """The word in this command that can delete or overwrite files, else ''."""
    hit = _DESTROYS.search(cmd or "")
    if hit is None:
        hit = _DESTROYS_TOO.search(cmd or "")
    return next((g.lower() for g in hit.groups() if g), "") if hit else ""


# These change no file's contents, so nothing is lost without a copy.
_KEEPS_FILES = {"chmod", "chown", "shutdown", "reboot"}


def copy_before(cmd: str, root: Path, store: Path | None = None) -> str:
    """Save a copy before a command that could change files — any command that
    isn't known to only read, since a script can delete without saying so.
    Returns why the files could not be brought back afterwards, else '' (only
    for a command that says it deletes: for the rest a missing copy is no
    reason to ask)."""
    word = destroys(cmd)
    if not word and (_only_reads(cmd) or _too_slow(root)):
        return ""
    try:
        rec = create(root, label=f"pre-{word or 'run'}", auto=True, store=store)
        why = "this folder is too big to keep a copy" if rec.get("skipped") else ""
    except Exception as e:                         # noqa: BLE001
        from .eventlog import log_swallowed
        log_swallowed("checkpoints.copy_before", e)
        why = "a copy could not be saved"
    if not why or not word or word in _KEEPS_FILES:
        return ""
    return f"it can delete or overwrite files, and {why}, so they can't be brought back"


def could_delete(cmd: str, root: Path) -> bool:
    """Worth comparing the folder's files before and after this command."""
    return bool(destroys(cmd)) or not (_only_reads(cmd) or _too_slow(root))


def _only_reads(cmd: str) -> bool:
    from .action_risk import only_reads
    return only_reads(cmd)


_SLOW: set[str] = set()            # Folders too big to look through before every command


def _too_slow(root: Path) -> bool:
    return str(Path(root)) in _SLOW


def _ckpt_root(root: Path) -> Path:
    return Path(root) / CKPT_DIR


def _git_head(root: Path) -> str | None:
    try:
        r = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(root),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        return r.stdout.strip() or None if r.returncode == 0 else None
    except Exception:
        return None


def _walk(root: Path):
    """(name, path, its stat) for every file and link a copy holds; folders
    that are left out are never entered."""
    top = str(root)
    for here, dirs, files in os.walk(top):
        links = [d for d in dirs if d not in EXCLUDE_PARTS and os.path.islink(os.path.join(here, d))]
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_PARTS and d not in links
                         and not (d == "checkpoints" and os.path.basename(here) == ".aura"))
        for f in sorted(files + links):
            if f in EXCLUDE_PARTS:
                continue
            p = os.path.join(here, f)
            try:
                yield os.path.relpath(p, top).replace(os.sep, "/"), p, os.lstat(p)
            except OSError:
                continue


def _files_now(root: Path) -> dict[str, tuple[str, os.stat_result]] | None:
    """What the folder holds; None = too much to keep a copy of."""
    out, total, t0 = {}, 0, time.monotonic()
    for rel, p, st in _walk(root):
        out[rel] = (p, st)
        total += st.st_size
        if total > MAX_TREE_BYTES:
            _SLOW.add(str(Path(root)))
            return None
    if time.monotonic() - t0 > SLOW_WALK_S:
        _SLOW.add(str(Path(root)))
    return out


def _read(p: str) -> bytes | None:
    try:
        with open(p, "rb") as f:
            return f.read()
    except OSError:
        return None                          # Unreadable file must not kill the checkpoint


def _last_list(croot: Path, root: Path, store: Path | None) -> tuple[dict | None, dict]:
    """The newest copy of this folder that is still whole: (record, its files)."""
    for rec in reversed(list_checkpoints(root, store)):
        if rec.get("files"):
            m = _file_list(croot, rec)
            if m is not None and m.get("root") == str(root.resolve()):
                return rec, m["files"]
            return None, {}
    return None, {}


def _file_list(croot: Path, rec: dict) -> dict | None:
    """The files of one copy and the archive each one is in, when all of them
    are still there."""
    try:
        m = json.loads((croot / rec["files"]).read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError):
        return None
    return m if all((croot / t).is_file() for t in {v[2] for v in m["files"].values()}) else None


def usable(rec: dict, store: Path) -> bool:
    """This copy can still be brought back (not cleared since, not skipped)."""
    croot = _ckpt_root(Path(store))
    if rec.get("files"):
        return _file_list(croot, rec) is not None
    return bool(rec.get("tar")) and (croot / rec["tar"]).is_file()


def create(root: Path, label: str = "", auto: bool = False,
           store: Path | None = None) -> dict:
    """Save a copy of the tree at `root` (the workspace) into `store` (the
    notebook; default root). Only files that changed since the last copy are
    saved again; the copy's list says which archive each file is in. Returns
    the history record (the last one again when an automatic copy would hold
    nothing new)."""
    root = Path(root)
    croot = _ckpt_root(store or root)
    croot.mkdir(parents=True, exist_ok=True)
    stem = time.strftime("%Y%m%d-%H%M%S") + (f"-{label}" if label else "")
    cid, n, taken = stem, 1, {r.get("id") for r in _records(croot)}
    while cid in taken or (croot / f"{cid}.tar.gz").exists():      # Two in one second: never over the other
        n += 1
        cid = f"{stem}-{n}"
    tar_path = croot / f"{cid}.tar.gz"

    now = _files_now(root)
    if now is None and auto:
        rec = {"id": cid, "ts": time.time(), "label": label, "auto": True,
               "skipped": f"more than {MAX_TREE_BYTES:,} bytes: too large for an automatic copy",
               "git_head": _git_head(root)}
        if label != "pre-run":
            _append_history(croot, rec)
        return rec
    if now is None:                                # Asked for by the user: any size
        now = {rel: (p, st) for rel, p, st in _walk(root)}

    last, had = _last_list(croot, root, store)
    listed = {rel: ([st.st_size, st.st_mtime_ns, had[rel][2]]
                    if rel in had and had[rel][:2] == [st.st_size, st.st_mtime_ns]
                    else [st.st_size, st.st_mtime_ns, tar_path.name])
              for rel, (_p, st) in now.items()}
    if auto and last is not None and listed == had:
        return last
    new = [rel for rel, v in listed.items() if v[2] == tar_path.name]
    plain = [rel for rel in new if not os.path.islink(now[rel][0])]
    # Opening a file is the slow part (a virus scanner looks at each): several
    # at a time, a few hundred files in memory at most
    from concurrent.futures import ThreadPoolExecutor
    with tarfile.open(tar_path, "w:gz", compresslevel=1) as tf, ThreadPoolExecutor(8) as pool:
        for rel in set(new) - set(plain):
            try:
                tf.add(now[rel][0], arcname=rel, recursive=False)
            except OSError:
                listed.pop(rel)
        for i in range(0, len(plain), 200):
            some = plain[i:i + 200]
            for rel, data in zip(some, pool.map(lambda r: _read(now[r][0]), some)):
                if data is None:
                    listed.pop(rel)
                    continue
                st = now[rel][1]
                ti = tarfile.TarInfo(rel)
                ti.size, ti.mtime, ti.mode = len(data), st.st_mtime, st.st_mode & 0o7777
                tf.addfile(ti, io.BytesIO(data))
    lst = croot / f"{cid}.files.json"
    lst.write_text(json.dumps({"root": str(root.resolve()), "files": listed}), encoding="utf-8")

    rec = {"id": cid, "ts": time.time(), "label": label, "auto": auto,
           "tar": tar_path.name, "files": lst.name, "bytes": tar_path.stat().st_size,
           "tree_bytes": sum(v[0] for v in listed.values()), "git_head": _git_head(root)}
    from .worktree import copy_name
    if copy_name(root):                  # Made in a separate git copy: goes back only there
        rec["copy"] = copy_name(root)
    _append_history(croot, rec)
    _prune(croot)
    return rec


def _records(croot: Path) -> list[dict]:
    out = []
    try:
        lines = (croot / HISTORY).read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def _prune(croot: Path) -> None:
    """Keep the newest KEEP_LAST of each kind (the user's own, automatic); an
    archive stays while a kept copy still needs a file in it. history.jsonl is
    never pruned — append-only sidecar."""
    recs = [r for r in _records(croot) if r.get("tar")]
    keep = [r for a in (True, False)
            for r in [x for x in recs if bool(x.get("auto")) is a][-KEEP_LAST:]]
    kept = {r["id"] for r in keep}
    need = {r["tar"] for r in keep}
    for r in keep:
        m = _file_list(croot, r) if r.get("files") else None
        need |= {v[2] for v in m["files"].values()} if m else set()
    for r in recs:
        gone = [] if r["id"] in kept else [r.get("files")]
        gone += [] if r["tar"] in need else [r["tar"]]
        for name in filter(None, gone):
            try:
                (croot / name).unlink(missing_ok=True)
            except OSError:
                pass


def retire(store: Path, copy: str) -> None:
    """The separate copy is gone: a new one with the same name starts clean."""
    croot = _ckpt_root(Path(store))
    if (croot / HISTORY).exists():
        _append_history(croot, {"retired": copy, "ts": time.time()})


def _append_history(croot: Path, rec: dict) -> None:
    croot.mkdir(parents=True, exist_ok=True)
    with open(croot / HISTORY, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def list_checkpoints(root: Path, store: Path | None = None) -> list[dict]:
    h = _ckpt_root(Path(store or root)) / HISTORY
    if not h.exists():
        return []
    out = []
    for ln in h.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if "gone" in rec:
            continue                         # What a command deleted, not a copy
        if rec.get("retired"):
            out = [r for r in out if r.get("copy") != rec["retired"]]
        else:
            out.append(rec)
    from .worktree import copy_name
    here = copy_name(root)               # The folder it was made in, never another one
    return [r for r in out if (r.get("copy") or "") == here]


def names(root: Path) -> set[str]:
    """The files a saved copy of this folder holds."""
    return {rel for rel, _p, _st in _walk(root) if ".aura" not in rel.split("/")}


def note_gone(root: Path, store: Path, chat: str, before: set[str]) -> None:
    """Remember which files this chat's command just deleted."""
    gone = sorted(before - names(root))
    if gone:
        from .worktree import copy_name
        _append_history(_ckpt_root(Path(store)), {
            "gone": gone[:200], "chat": chat, "ts": time.time(), "copy": copy_name(root)})


def gone_files(root: Path, store: Path, chat: str, since: float = 0) -> dict[str, float]:
    """{file: when} for what this chat's commands deleted and is still missing."""
    from .worktree import copy_name
    out: dict[str, float] = {}
    try:
        lines = (_ckpt_root(Path(store)) / HISTORY).read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("chat") == chat and rec.get("copy", "") == copy_name(root) \
                and rec.get("ts", 0) >= since:
            out.update({n: rec["ts"] for n in rec.get("gone", []) if not (Path(root) / n).exists()})
    return out


def restore(root: Path, cid: str | None = None,
            store: Path | None = None) -> str:
    """Restore the latest (or a given) checkpoint over the engagement root.
    The tar is extracted to a STAGING dir first, then merged in (mv-first:
    files are moved into place, staging removed after — never a partial
    extract straight over live files)."""
    root = Path(root)
    croot = _ckpt_root(store or root)
    recs = [r for r in list_checkpoints(root, store) if r.get("tar")]
    if cid:
        recs = [r for r in recs if r["id"] == cid]
    if not recs:
        return "no checkpoints to restore"
    rec = recs[-1]
    if not usable(rec, store or root):
        return f"checkpoint '{rec['id']}' is no longer there (cleared or deleted)"
    staging = croot / f".staging-{rec['id']}"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    where: dict[str, set[str] | None] = {rec["tar"]: None}      # None = everything in it
    if rec.get("files"):
        where = {}
        for rel, v in (_file_list(croot, rec) or {"files": {}})["files"].items():
            where.setdefault(v[2], set()).add(rel)
    for tar, rels in where.items():
        with tarfile.open(croot / tar, "r:gz") as tf:
            if hasattr(tarfile, "fully_trusted_filter"):
                tf.extraction_filter = tarfile.fully_trusted_filter    # We made this tar ourselves
            tf.extractall(staging, members=None if rels is None else
                          [m for m in tf if m.name in rels])

    moved = 0
    for p in sorted(staging.rglob("*")):
        rel = p.relative_to(staging)
        dest = root / rel
        if p.is_symlink():
            dest.unlink(missing_ok=True)
        elif p.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(p), str(dest))  # Mv-first: move, not delete+write
        moved += 1
    shutil.rmtree(staging, ignore_errors=True)
    return f"restored checkpoint {rec['id']} ({moved} files into {root})"
