"""Project and notebook routes (B.15): cards, memory tiers, notebook files.

The engine's own functions do every write (memory_store.forget, the notebook
files) — the routes never touch the user's folder directly.
"""

from __future__ import annotations

import json
import subprocess as sp
from pathlib import Path

from .errors import Refused


def _json(h, code: int, payload: dict) -> None:
    h.answer(code, json.dumps(payload, default=str).encode("utf-8"),
             "application/json; charset=utf-8")


def _eng(app) -> Path:
    return Path(app.runtimes.eng)


def _workspace(app) -> Path:
    ws = getattr(app, "workspace", None)
    if ws is not None:
        return Path(ws)
    from ..paths import workspace_for
    return workspace_for(_eng(app))


def _git_branch(root: Path) -> str:
    try:
        out = sp.run(["git", "-C", str(root), "branch", "--show-current"],
                     capture_output=True, text=True, timeout=5)
        return out.stdout.strip()
    except Exception:                         # noqa: BLE001 - no git, no branch
        return ""


def _counts(root: Path) -> dict:
    from .. import session_store
    chats = 0
    try:
        chats = len(list((root / "sessions").glob("*.jsonl")))
    except Exception:                         # noqa: BLE001
        pass
    todo = root / "todos.jsonl"
    todo_n = sum(1 for ln in todo.read_text(encoding="utf-8").splitlines()
                 if ln.strip()) if todo.exists() else 0
    mem = root / "memory"
    mem_n = sum(1 for p in [mem / "MEMORY.md", mem / "USER.md"] if p.exists()
                for ln in p.read_text(encoding="utf-8").splitlines()
                if ln.startswith("- "))
    return {"chats": chats, "todo": todo_n, "memory": mem_n}


def _folder_of(nb: Path) -> tuple[Path | None, bool]:
    """A notebook's project folder and whether it is still there."""
    from .. import paths
    try:
        folder = Path(json.loads((nb / "workspace.json").read_text(encoding="utf-8"))["path"])
        return folder, folder.is_dir()
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if nb.resolve() == paths.no_project_dir().resolve():
        return None, True
    return nb, nb.is_dir()


def project_rows(app) -> list[dict]:
    """Every project of this profile, the open one first, then by last use.
    The one entry without a folder is "No project"."""
    from .. import paths
    here = _eng(app).resolve()
    nowhere = paths.no_project_dir()             # Always offered, made on first use
    found = [here, nowhere]
    kept = paths.profile_dir() / "projects"
    if kept.is_dir():
        found += [d for d in sorted(kept.iterdir()) if d.is_dir()]
    rows, seen = [], set()
    for nb in found:
        key = nb.resolve()
        if key in seen:
            continue
        seen.add(key)
        folder, present = _folder_of(nb)
        chats = nb / "sessions"
        rows.append({"id": nb.name, "root": str(nb),
                     "name": folder.name or str(folder) if folder else "No project",
                     "folder": str(folder) if folder else "",
                     "missing": not present, "here": key == here,
                     "used": chats.stat().st_mtime if chats.is_dir() else 0})
    names = [r["name"] for r in rows]
    for r in rows:                               # Two folders called "app"
        if r["folder"] and names.count(r["name"]) > 1:
            r["name"] = f"{r['name']} ({Path(r['folder']).parent.name})"
    rows.sort(key=lambda r: (not r["here"], -r["used"]))
    return rows


def projects_list(h, app, query) -> None:  # GET projects
    cards = []
    for row in project_rows(app):
        root = Path(row.pop("root"))
        cards.append({**row, "counts": _counts(root),
                      "branch": _git_branch(Path(row["folder"]))
                      if row["here"] and row["folder"] and not row["missing"] else ""})
    _json(h, 200, {"projects": cards})


def _switched(h, app, answer: dict) -> None:
    if answer.get("url"):
        app.close_when_unused = True             # The window is leaving this app
        _json(h, 200, {"ok": True, "url": answer["url"]})
        return
    _json(h, 200, {"ok": False, "error": answer.get("error") or "Aura could not open it"})


def running_app(eng: Path, profile: str | None = None):
    """Another project's running Aura, or None. Never starts one."""
    from ..runtime.remote import RemoteCore
    from ..uiserver import launch
    if launch.probe_lock(profile, eng) is None:
        return None
    return RemoteCore.discover(profile_name=profile, eng=eng)


def close_app(eng: Path) -> bool:
    """End a project's Aura that no window and no work uses. False: in use."""
    import time
    from ..uiserver import launch
    from ..uiserver.attach import AttachError
    try:
        there = running_app(eng)
        if there is None:
            return True
        pid = (launch.read_lock(None, eng) or {}).get("pid")
        if not there.json("POST", "/api/v1/quit", {"if_unused": True}).get("ok"):
            return False
    except AttachError:
        return False
    end = time.monotonic() + 15
    while time.monotonic() < end:
        if not pid or not launch._pid_alive(int(pid)):
            return True
        time.sleep(0.1)
    return False


def _chosen_folder(h, body) -> Path | None:
    """The folder in the body, or the one picked in the computer's own folder
    window. None: already answered (cancelled, not there, or not a good place)."""
    from .. import paths
    from ..uiserver import switch
    raw = str(body.get("folder") or "").strip()
    if not raw:
        answer = switch.run(["pick"], profile=paths.profile_name(), timeout=None)
        if answer.get("error"):
            _json(h, 200, {"ok": False, "error":
                           "the folder window can't open on this computer"})
            return None
        raw = str(answer.get("folder") or "")
        if not raw:
            _json(h, 200, {"ok": False, "cancelled": True})
            return None
    folder = next((Path(c) for c in paths.path_candidates(raw) if Path(c).is_dir()), None)
    why = folder and paths.unsafe_workspace(folder)
    if folder is None or why:
        _json(h, 200, {"ok": False, "error": f"no such folder: {raw}" if folder is None
                       else f"{folder} is {why} — choose a folder with your own files"})
        return None
    return folder


def _lost_project(h, app, body) -> dict | None:
    """A project whose folder is gone and that no window uses, else None (answered)."""
    row = next((r for r in project_rows(app) if r["id"] == body["id"]), None)
    if row is None:
        _json(h, 404, {"ok": False, "error": "no such project"})
    elif row["here"] or not row["missing"]:
        _json(h, 200, {"ok": False, "error": "this project's folder is where it was"})
    elif not close_app(Path(row["root"])):
        _json(h, 200, {"ok": False, "error": f"{row['name']} is still open in another window. Close it first"})
    else:
        return row
    return None


def _to_trash(nb: Path) -> None:
    import shutil
    import time
    from ..paths import aura_home
    trash = aura_home() / "trash" / "projects"
    trash.mkdir(parents=True, exist_ok=True)
    shutil.move(str(nb), str(trash / f"{nb.name}-{time.strftime('%Y%m%d-%H%M%S')}"))


def projects_move(h, app, body) -> None:  # POST projects/move {id, folder?}
    """The project's folder is somewhere else now: its chats and notes follow."""
    from .. import paths
    row = _lost_project(h, app, body)
    folder = row and _chosen_folder(h, body)
    if not row or folder is None:
        return
    nb, dest = Path(row["root"]), paths.project_dir(folder)
    taken = f"{folder} is already a project with its own chats"
    if paths.has_aura_state(folder):
        _json(h, 200, {"ok": False, "error": taken})
        return
    try:
        if dest.exists():                        # Opened by mistake before: nothing in it yet
            if any((dest / "sessions").rglob("*.jsonl")) or not close_app(dest):
                _json(h, 200, {"ok": False, "error": taken})
                return
            _to_trash(dest)
        nb.rename(dest)
    except OSError as e:
        _json(h, 200, {"ok": False, "error": f"it could not be moved: {e.strerror or e}"})
        return
    paths.remember_workspace(dest, folder)
    _json(h, 200, {"ok": True, "id": dest.name})


def projects_forget(h, app, body) -> None:  # POST projects/forget {id}
    """Out of the list; its chats and notes go to Aura's trash folder."""
    row = _lost_project(h, app, body)
    if row is None:
        return
    try:
        _to_trash(Path(row["root"]))
    except OSError as e:
        _json(h, 200, {"ok": False, "error": f"it could not be removed: {e.strerror or e}"})
        return
    _json(h, 200, {"ok": True})


def projects_open(h, app, body) -> None:  # POST projects/open {id | folder | pick}
    """The address of another project's app; the window then goes there."""
    from .. import paths
    from ..uiserver import switch
    me = paths.profile_name()
    if body.get("id"):
        row = next((r for r in project_rows(app) if r["id"] == body["id"]), None)
        if row is None:
            _json(h, 404, {"ok": False, "error": "no such project"})
            return
        if row["here"]:
            _json(h, 200, {"ok": True, "here": True})
            return
        if row["missing"]:
            _json(h, 200, {"ok": False, "error":
                           f"the folder is gone: {row['folder']}. Put it back, or choose "
                           "its new place in the project's menu"})
            return
        folder = Path(row["folder"] or row["root"])
        if not row["folder"]:
            folder.mkdir(parents=True, exist_ok=True)
    else:
        folder = _chosen_folder(h, body)
        if folder is None:
            return
        if folder.resolve() == _workspace(app).resolve():
            _json(h, 200, {"ok": True, "here": True})
            return
    _switched(h, app, switch.run(["open", "--dir", str(folder)], profile=me, timeout=60))


# --- profiles ----------------------------------------------------------------

def _profile_open(name: str) -> bool:
    """An Aura window or service of this profile is running."""
    from ..paths import profile_dir
    from ..uiserver.launch import _pid_alive
    for lock in profile_dir(name).glob("app/*/app.lock"):
        try:
            if _pid_alive(int(json.loads(lock.read_text(encoding="utf-8"))["pid"])):
                return True
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return False


def profiles_list(h, app, query) -> None:  # GET profiles
    from .. import workprofiles
    from ..paths import profile_name
    current = profile_name()
    rows = []
    for name in workprofiles.names():
        models, projects = workprofiles.counts(name)
        rows.append({"name": name, "here": name == current,
                     "models": models, "projects": projects,
                     "can_delete": name not in ("default", current)})
    _json(h, 200, {"current": current, "profiles": rows})


def profiles_open(h, app, body) -> None:  # POST profiles/open {name}
    from .. import workprofiles
    from ..paths import profile_name, valid_profile_name
    from ..uiserver import switch
    name = str(body.get("name") or "")
    if not valid_profile_name(name) or not workprofiles.exists(name):
        _json(h, 404, {"ok": False, "error": f"no profile '{name}'"})
        return
    if name == profile_name():
        _json(h, 200, {"ok": True, "here": True})
        return
    _switched(h, app, switch.run(["open", "--last"], profile=name, timeout=60))


def profiles_create(h, app, body) -> None:  # POST profiles {name, copy_models}
    from .. import workprofiles
    import unicodedata
    from ..paths import valid_profile_name
    # The name is also a folder's: "My café" is made as "My-cafe"
    name = "".join(c for c in unicodedata.normalize("NFKD", str(body.get("name") or ""))
                   if not unicodedata.combining(c))
    name = "-".join(name.replace("'", "").split())
    if not valid_profile_name(name):
        _json(h, 200, {"ok": False, "error": "a profile's name can have English letters, "
                       "numbers, spaces, - and _"})
        return
    ok, note = workprofiles.create_apart(name, bool(body.get("copy_models")))
    _json(h, 200, {"ok": ok, "note": note, "name": name} if ok else {"ok": False, "error": note})


def profiles_delete(h, app, body) -> None:  # POST profiles/delete {name}
    from .. import workprofiles
    from ..paths import profile_name, valid_profile_name
    name = str(body.get("name") or "")
    if not valid_profile_name(name) or name == profile_name():
        _json(h, 200, {"ok": False, "error": "the profile you are in can't be deleted"})
        return
    if _profile_open(name):                      # Left behind by a window that moved on
        from ..uiserver import switch
        if not switch.run(["close"], profile=name, timeout=60).get("closed"):
            _json(h, 200, {"ok": False, "error": f"'{name}' is open in another window, or "
                           "Aura is still working there. Finish that first"})
            return
    ok, note = workprofiles.delete(name, assume_yes=True)
    _json(h, 200, {"ok": ok, "note": note} if ok else {"ok": False, "error": note})


def memory_list(h, app, query) -> None:  # GET memory — B.15.2 rows
    from .. import memory_store
    root = _eng(app)                             # Aura's notes, never the user's folder
    rows = []
    for e in memory_store.entries(root):
        meta = e.get("meta") or {}
        rows.append({
            "text": e.get("text", ""),
            "tier": meta.get("tier", ""),
            "section": e.get("section", ""),
            "file": str(e.get("file", "")),
            "said": meta.get("said", ""),
            "stale": e.get("meta", {}).get("stale", ""),
            "source": meta.get("from") or meta.get("chat", ""),
            "at": meta.get("at", meta.get("ts")),
        })
    _json(h, 200, {"entries": rows})


def memory_forget(h, app, body) -> None:  # POST memory/forget
    from .. import memory_store
    root = _eng(app)                             # Aura's notes, never the user's folder
    out = memory_store.forget(root, str(body.get("match", "")))
    _json(h, 200, {"ok": True, "note": out})


def notebook_get(h, app, query) -> None:  # GET notebook — B.15.3 sections
    from ..constraints import _read_rules

    root = _eng(app)                             # Aura's notes, never the user's folder

    def _read(p: Path) -> list[str]:
        return (p.read_text(encoding="utf-8").splitlines() if p.exists() else [])

    rules = _read_rules(root)
    if _workspace(app).resolve() != root.resolve():   # A chat obeys both places
        rules += [r for r in _read_rules(_workspace(app)) if r not in rules]
    todo = []
    for ln in _read(root / "todos.jsonl"):
        if not ln.strip():
            continue
        try:
            rec = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if rec.get("record") != "todo":
            continue
        todo.append({key: rec.get(key) for key in ("id", "text", "status", "chat", "ts")})
    results = _read(root / "RESULTS.md")
    journal = _read(root / "notes.md")
    standing = _read(_workspace(app) / "AGENTS.md")
    receipts = sorted((root / "receipts").glob("*.json")
                      if (root / "receipts").exists() else [])
    _json(h, 200, {
        "rules": rules,
        "todo": todo,
        "results": results,
        "journal": journal,
        "standing": standing,
        "receipts": [p.name for p in receipts[:50]],
        "footer": "Aura writes nothing in your code folder",
    })


def notebook_standing_open(h, app, body) -> None:  # POST notebook/standing/open
    """Open only the workspace's discovered AGENTS.md, adapted from commands_open."""
    path = _workspace(app) / "AGENTS.md"
    if not path.is_file() or path.is_symlink():
        _json(h, 404, {"ok": False, "opened": False,
                       "error": "no regular AGENTS.md standing instructions file"})
        return
    path = path.resolve()
    from ..open_file import open_file
    why = open_file(path)
    if why:
        _json(h, 200, {"ok": False, "opened": False, "error": f"could not open the standing instructions: {why}"})
        return
    _json(h, 200, {"ok": True, "opened": True})


def notebook_rules(h, app, body) -> None:  # POST notebook/rules {op, text}
    from .. import constraints

    root = _eng(app)
    op = str(body.get("op", "add"))
    text = str(body.get("text", "")).strip()
    if op == "add":
        if not text:
            _json(h, 400, {"ok": False, "error": "no rule given"})
            return
        _json(h, 200, {"ok": True, "note": constraints.add_rule(root, text)})
        return
    if op == "remove":
        if constraints.resolve_rule(root, text) is None \
                and constraints.resolve_rule(_workspace(app), text) is not None:
            root = _workspace(app)
        _json(h, 200, {"ok": True, "note": constraints.remove_rule(root, text)})
        return
    _json(h, 400, {"ok": False, "error": "op must be add or remove"})
