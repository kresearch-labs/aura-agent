"""/worktree for an open chat, in the desktop and the terminal alike.

`new` makes a separate git copy (worktree.py) and the chat goes on inside it;
`done` merges, keeps or removes the copy and the chat goes back to the project
folder. It stays the same chat in the same project: its record remembers which
copy it works in, so it is still there after a restart.
"""
from __future__ import annotations

from pathlib import Path

from .. import worktree as WT


def folder_for(eng, session) -> tuple[Path | None, str]:
    """(the separate copy this chat works in or None, its name when it is gone)."""
    name = str((getattr(session, "flags", None) or {}).get("copy") or "")
    if not name:
        return None, ""
    from ..paths import workspace_for
    folder = WT.copy_folder(workspace_for(Path(eng)), name)
    return folder, ("" if folder else name)


def _say(*lines: str) -> dict:
    return {"lines": [{"text": t, "spans": []} for t in lines], "task": None, "exit": False}


def _busy(rt) -> str:
    """Why this chat can't change folders right now, else ''."""
    if rt.running or rt.pending or rt.queued:
        return "Aura is still working in this chat — use /worktree again when it finishes"
    reg = getattr(rt.m, "_procs", None)
    names = [p.name or p.id for p in list(getattr(reg, "procs", {}).values()) if p.running()]
    if names:
        return ("stop what this chat started first — still running here: "
                + ", ".join(names[:4]))
    return ""


def _move(rt, name: str, change=None) -> tuple[dict, str]:
    """Close the chat, run `change`, open it again in the copy `name` ('' = the
    project folder). When `change` fails, the chat stays where it was."""
    before = str((rt.session.flags or {}).get("copy") or "")
    runtimes, session, cid = rt.runtimes, rt.session, rt.chat_id
    runtimes.close(cid)                  # Nothing may hold the folder while it changes
    try:
        said = change() if change else ""
    except Exception as e:               # noqa: BLE001 - said below; the chat must reopen
        name, said = before, f"/worktree failed: {e}"
    session.record_flags(copy=name)
    runtimes.reopen(session)
    runtimes.bus.publish(cid, "chat_meta", {"copy": name, "text": said})
    return {"switch_chat_id": cid}, said


def command(rt, args: list[str]) -> dict:
    sub = args[0].lower() if args else ""
    ws = rt.workspace
    try:
        if sub in ("new", "done"):
            why = _busy(rt)
            if why:
                return _say(why)
        if sub == "new":
            if WT.copy_name(ws):
                return _say(f"this chat already works in the separate copy {Path(ws).name} — "
                            "/worktree done first")
            info = WT.new(ws, " ".join(args[1:]))
            made = ((f"opened the separate copy {info['path'].name} again"
                     if info.get("reopened") else
                     f"made a separate copy, {info['path'].name} — branch {info['branch']}")
                    + (f" · copied {', '.join(info['copied'][:4])}" if info["copied"] else ""))
            extra, _ = _move(rt, info["path"].name)
            return {**_say(made, "this chat now works there; your project folder stays as it is",
                           f"  {info['path']}",
                           "/worktree done when it's finished"), **extra}
        if sub == "done":
            return _done(rt, Path(ws))
        here = WT.copy_name(ws)
        lines = ([f"this chat works in the separate copy {here} — /worktree done when it's finished"]
                 if here else [])
        lines += [f"{i['path'].name} — branch {i['branch']}" for i in WT.listing(ws)] or \
            ["no separate copies — /worktree new [name] makes one"]
        return _say(*lines)
    except Exception as e:               # noqa: BLE001 - said in the chat, like the terminal
        return _say(f"/worktree failed: {e}")


def _done(rt, ws: Path) -> dict:
    name = WT.copy_name(ws)
    if not name:
        return _say("this chat isn't in a separate copy — /worktree new makes one")
    others = [r.chat_id for r in list(rt.runtimes.by_id.values())
              if r is not rt and WT.copy_name(r.workspace) == name]
    st, main = WT.state(ws), WT.main_root(ws)
    pick = "remove"
    if st["dirty"] or st["commits"]:
        into = WT._git(main, "rev-parse", "--abbrev-ref", "HEAD")[1].strip()
        lose = [f"{n} {word}{'s' if n != 1 else ''}" for n, word in
                ((len(st["dirty"]), "changed file"), (st["commits"], "commit")) if n]
        pick = rt._ctx_choose(f"The separate copy has work in it ({' and '.join(lose)}).", [
            (f"Merge it into {into}", "merge"),
            (f"Keep it — /worktree new {name} opens it again", "keep"),
            (f"Remove it — loses {' and '.join(lose)}", "remove")])
        if pick is None:
            return _say("nothing changed — this chat stays in the separate copy")
        why = _busy(rt)                  # A message may have come in while the question was open
        if why:
            return _say(why)
    if pick != "keep" and others:
        return _say("another open chat works in this copy (#" + ", #".join(others)
                    + ") — finish there first, or keep the copy")
    if pick == "keep":
        extra, said = _move(rt, "")
        said = said or f"kept {name} — branch {st['branch']}"
    else:
        def change() -> str:
            out = WT.merge(ws) if pick == "merge" else WT.remove(ws)
            # its undo copies must never land in a later copy with the same name
            from ..checkpoints import retire
            from ..shadow_bridge import retire_copy
            retire_copy(rt.eng, name)
            retire(rt.eng, name)
            return out
        extra, said = _move(rt, "", change)
    if said.startswith("/worktree failed"):
        return {**_say(said), **extra}
    return {**_say(said, "this chat works in your project folder again"), **extra}
