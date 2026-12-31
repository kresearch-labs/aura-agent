"""Work routes: processes ('s panel; the tabs land in).

Everything here reads the process registry in tools/process.py — the same
surface the engine's own tools use, so the panel shows exactly what Aura sees.
"""

from __future__ import annotations

import json
from pathlib import Path
from ..paths import workspace_for as _workspace_for


def _json(h, code: int, payload: dict) -> None:
    h.answer(code, json.dumps(payload, default=str).encode("utf-8"),
             "application/json; charset=utf-8")


def processes_list(h, app, query) -> None:  # GET processes — Part C 677
    # desktop glue over the engine's registries (the 0.3.2 engine has no
    # snapshot_all helper — the shape is built here from the live objects)
    from ..secrets_guard import scrub_secrets
    from ..tools import process as _p
    owners = [(str(chat_id), rt, getattr(getattr(rt, "m", None), "_procs", None))
              for chat_id, rt in (getattr(app.runtimes, "by_id", {}) or {}).items()]
    out = []
    for reg in list(_p._ALL):
        owner_chat, owner_rt = next(
            ((chat_id, rt) for chat_id, rt, owned in owners if owned is reg), ("", None))
        with reg.lock:
            procs = list(getattr(reg, "procs", {}).values())
        for p in procs:
            try:
                request_id = str(getattr(p, "request_id", "") or getattr(p, "request", "") or "")
                if owner_rt is not None and not request_id:
                    for request in owner_rt.requests.open(owner_chat):
                        data = getattr(request, "payload", {}) or {}
                        linked_process = str(data.get("process_id") or data.get("process") or "")
                        if request.kind == "secret" and linked_process == str(p.id):
                            request_id = request.id
                            break
                out.append({
                    "id": p.id,
                    "name": p.name,
                    "cmd": p.cmd,
                    "pid": p.pid,
                    "port": p.port,
                    "running": p.running(),
                    "waiting": bool(p.waiting_prompt()),
                    "prompt": scrub_secrets(p.waiting_prompt()),
                    "exit_code": p.exit_code,
                    "stopped": bool(getattr(p, "stopped_here", False)),
                    "started": p.started,
                    "chat": owner_chat,
                    "chat_title": str(getattr(getattr(owner_rt, "session", None), "title", "") or ""),
                    "request_id": request_id,
                })
            except Exception:              # noqa: BLE001 - a dying proc must not break the list
                continue
    _json(h, 200, {"list": out})


def tabs_used(h, app, chat_id: str) -> None:  # GET chats:id/tabs
    """Which work tabs have something in them, so the strip shows only those."""
    from ..tools import browser, process as _p
    from .chats import _changes
    eng = Path(app.runtimes.eng)
    mine = getattr(getattr(app.runtimes.get(chat_id), "m", None), "_procs", None)
    findings = eng / "findings.jsonl"
    _json(h, 200, {
        "diff": bool(_changes(app, chat_id)),
        "process": any(getattr(reg, "procs", None) for reg in list(_p._ALL) if reg is mine),
        "browser": browser.view_state(chat_id).get("yours", False),
        "report": findings.exists() and findings.stat().st_size > 0,
        "transcript": False, "checkpoints": False})


def process_output(h, app, proc_id: str, query) -> None:  # GET processes:id/output
    # desktop glue over the engine's registries: locate the Proc across all
    # registries, then shape its lines (the 0.3.2 find() returns a Registry)
    from ..tools import process as _p
    found = None
    for reg in list(_p._ALL):
        with reg.lock:
            p = reg.procs.get(proc_id) or next(
                (x for x in reg.procs.values() if str(x.id) == str(proc_id)), None)
            if p is not None:
                found = p
                break
    if found is None:
        _json(h, 200, {"lines": [], "next": 0})
        return
    try:
        after = int(str(query.get("after", "0") or 0))
    except ValueError:
        after = 0
    # the program keeps only its newest lines, so the count goes on past the list
    with found.lock:
        lines, total = list(found.lines), found.total
    fresh = lines[-(total - after):] if after < total else []
    _json(h, 200, {"lines": fresh, "next": total})


def process_input(h, app, proc_id: str, body) -> None:  # POST processes:id/input
    # desktop glue over the engine's registries (the 0.3.2 engine has no
    # module-level find() — the Proc comes from a Registry's procs dict)
    from ..tools import process as P
    proc = None
    for reg in list(P._ALL):
        with reg.lock:
            p = reg.procs.get(proc_id) or next(
                (x for x in reg.procs.values() if str(x.id) == str(proc_id)), None)
            if p is not None:
                proc = p
                break
    if proc is None:
        _json(h, 404, {"ok": False, "error": "no such process"})
        return
    text = str(body.get("text", ""))     # Enter sends: guarantee line termination
    # a Windows terminal takes Enter as \r\n, as Aura's own process_input sends it
    proc.type_in(text.rstrip("\r\n") + ("\r\n" if P._IS_WIN else "\n"))
    _json(h, 200, {"ok": True})


def process_stop(h, app, proc_id: str, body) -> None:  # POST processes:id/stop
    from ..tools import process as P
    proc = None
    for reg in list(P._ALL):
        with reg.lock:
            proc = proc or reg.procs.get(proc_id)
    if proc is None:
        _json(h, 404, {"ok": False, "error": "no such process"})
        return
    if not proc.running():
        _json(h, 409, {"ok": False, "error": "this program has already ended"})
        return
    proc.stopped_here = True
    P._kill(proc)
    _json(h, 200, {"ok": True})


# --- the work tabs (7.4–7.7) ---------------------------------------------------

_SHOT: dict = {"hash": "", "id": ""}


def _keep_shot(eng: Path, raw: bytes) -> str:
    """The browser's newest picture: a new file only when the page looks
    different, and the one it replaces goes (the tab asks every 2 seconds)."""
    import hashlib
    from ..uiapi.files import _store_dir, store_put
    digest = hashlib.sha256(raw).hexdigest()
    folder = _store_dir(eng, "shots")
    if digest == _SHOT["hash"] and _SHOT["id"] and (folder / _SHOT["id"]).exists():
        return _SHOT["id"]
    old, new = _SHOT["id"], store_put(eng, "shots", "browser.png", raw)
    _SHOT.update(hash=digest, id=new)
    if old:
        (folder / old).unlink(missing_ok=True)
    return new


def browser_view(h, app, query) -> None:  # GET browser/view — Part C 681
    from ..tools.browser import view_state
    st = view_state(str(query.get("chat", "") or ""))
    jpeg = st.pop("jpeg", None)
    fid = ""
    if jpeg:
        try:
            fid = _keep_shot(Path(app.runtimes.eng), jpeg)
        except Exception:                 # noqa: BLE001
            fid = ""
    _json(h, 200, {**st, "shot": fid})


def report(h, app, query) -> None:  # GET report — Part C 682
    from ..engine.report import generate_report
    from ..finding_card import finding_card
    from ..tools.findings import FindingStore
    from pathlib import Path as _P
    eng = _P(app.runtimes.eng) if app.runtimes is not None else None
    if eng is None:
        _json(h, 200, {"findings": [], "results": [], "report": ""})
        return
    store = FindingStore(eng / "findings.jsonl")
    reportable = {row["id"] for row in store.reportable()}
    findings = [{**row,
                 "card_full": finding_card(row, "full"),
                 "card_key": finding_card(row, "key")}
                for row in store.records]
    _json(h, 200, {
        "findings": findings,
        "results": [row for row in findings if row["id"] in reportable],
        "report": generate_report(eng, store),
    })


def report_verify(h, app, body) -> None:  # POST report/verify — receipts chain
    from ..receipts import verify_chain
    from pathlib import Path as _P
    eng = _P(app.runtimes.eng) if app.runtimes is not None else None
    if eng is None:
        _json(h, 503, {"ok": False, "error": "no runtime"})
        return
    _json(h, 200, verify_chain(eng))


def process_restart(h, app, proc_id: str, body) -> None:  # POST processes:id/restart
    """Same command, fresh process — desktop glue over the engine's
    registries: find the Proc across all registries, then the owning
    registry's start(restart=True) stops the twin and spawns again."""
    from ..tools import process as P
    proc = None
    for reg in list(P._ALL):
        with reg.lock:
            p = reg.procs.get(proc_id) or next(
                (x for x in reg.procs.values() if str(x.id) == str(proc_id)), None)
            if p is not None:
                proc = p
                break
    if proc is None:
        _json(h, 404, {"ok": False, "error": "no such process"})
        return
    cmd = getattr(proc, "cmd", "")
    if not cmd:
        _json(h, 400, {"ok": False, "error": "the process carries no command to restart"})
        return
    for rt in (app.runtimes.by_id or {}).values():
        reg = getattr(getattr(rt, "m", None), "_procs", None)
        if reg is not None and proc_id in getattr(reg, "procs", {}):
            out = reg.start(cmd, name=getattr(proc, "name", ""), restart=True)
            _json(h, 200, {"ok": True, "note": str(out)[:200]})
            return
    _json(h, 404, {"ok": False, "error": "the process's registry is not open — start it again from the chat"})


# --- checkpoints (B.10 / Part C 675–676) --------------------------------------

def _checkpoint_places(app, chat_id: str = ""):
    """(the user's folder, Aura's own folder that keeps the copies) — the same
    two the engine and /checkpoint use; nothing is written in the user's folder."""
    from pathlib import Path as _P
    ws = getattr(app, "workspace", None)
    eng = _P(app.runtimes.eng) if getattr(app, "runtimes", None) is not None else None
    if chat_id:                              # A chat may work in its separate copy
        from .chats import _workspace_of
        ws = _workspace_of(app, chat_id) or ws
    root = _P(ws) if ws else (_workspace_for(eng) if eng is not None else None)
    return root, eng or root


def checkpoints_list(h, app, query) -> None:  # GET checkpoints
    from ..checkpoints import CKPT_DIR, list_checkpoints
    rows = []
    root, store = _checkpoint_places(app, str(query.get("chat", "") or ""))
    if root is not None:
        kept = (store / CKPT_DIR)
        for rec in list_checkpoints(root, store):
            if not rec.get("tar") or not (kept / rec["tar"]).is_file():
                continue              # Too big to copy, or cleared since: nothing to restore
            rows.append({"id": rec.get("id", ""), "label": rec.get("label", ""),
                         "auto": bool(rec.get("auto")), "bytes": rec.get("bytes", 0),
                         "ts": rec.get("ts", 0)})
    _json(h, 200, {"list": rows})


def checkpoints_create(h, app, body) -> None:  # POST checkpoints {action:"create"|"restore",...}
    root, store = _checkpoint_places(app, str(body.get("chat", "") or ""))
    if root is None:
        _json(h, 400, {"ok": False, "error": "no workspace"})
        return
    if str(body.get("action", "create")) == "restore":
        from ..checkpoints import restore
        _json(h, 200, {"ok": True, "note": restore(root, body.get("id"), store)})
        return
    from ..checkpoints import create
    rec = create(root, label=str(body.get("label", "")), auto=False,
                 store=store)
    _json(h, 200, {"id": rec.get("id", "")})
