"""What a window remembers. Every project's app has its own address, so the
browser's own storage would forget it all in the next project: the panes'
sizes belong to the profile, open chats and unsent words to the project."""
from __future__ import annotations

import json
import threading
from pathlib import Path

_LOCK = threading.Lock()


def _files(app) -> tuple[Path, Path]:
    from ..uiserver.launch import core_dir
    eng = Path(app.runtimes.eng)
    return core_dir(None, eng).parent / "layout.json", core_dir(None, eng) / "view.json"


def _read(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(p: Path, d: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def view_get(h, app) -> None:  # GET view
    from .. import session_store
    from .chats import _json
    layout, mine = _files(app)
    d = _read(mine)
    there = {s["id"]: s for s in session_store.list_sessions(Path(app.runtimes.eng))}
    tabs = [{"id": i, "title": there[i].get("title") or there[i].get("preview") or ""}
            for i in d.get("tabs") or [] if i in there]
    drafts = {i: t for i, t in (d.get("drafts") or {}).items() if not i or i in there}
    _json(h, 200, {"layout": _read(layout), "tabs": tabs, "drafts": drafts})


def view_save(h, app, body) -> None:  # POST view {layout?, tabs?, drafts?}
    from .chats import _json
    layout, mine = _files(app)
    try:
        with _LOCK:
            if "layout" in body:
                _write(layout, {**_read(layout), **body["layout"]})
            if "tabs" in body or "drafts" in body:
                _write(mine, {**_read(mine), **{k: body[k] for k in ("tabs", "drafts") if k in body}})
    except OSError as e:
        _json(h, 200, {"ok": False, "error": str(e)[:200]})
        return
    _json(h, 200, {"ok": True})
