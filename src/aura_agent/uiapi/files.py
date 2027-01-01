"""Fixed-store file serving and attachment uploads (plan 3.6).

Stores live under the notebook: `.app/{attachments,artifacts,shots}/`. Uploads
come as base64 JSON. Downloads are inline for images the browser draws, a
download elsewhere. Nothing outside the stores is ever read.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import time
from pathlib import Path

from .errors import Refused

STORES = ("attachments", "artifacts", "shots")
UPLOAD_MAX = 25 * 1024 * 1024                        # Decoded bytes

_IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}
_IMG_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
             ".gif": "image/gif", ".webp": "image/webp", ".svg": "image/svg+xml"}


def _store_dir(eng: Path, store: str) -> Path:
    if store not in STORES:
        raise Refused(f"no such store: {store}")
    base = Path(eng).resolve()
    root = base / ".app" / store
    # The upload directory itself must be the normal lexical store, not a
    # symlink elsewhere (including elsewhere inside this engagement).
    if root.resolve() != root:
        raise Refused(f"no such store: {store}")
    root.mkdir(parents=True, exist_ok=True)
    return root


def store_get(eng: Path, store: str, fid: str) -> Path:
    """Read path, jailed inside the store (a '.', '/' or '\\' never escapes)."""
    root = _store_dir(eng, store)
    if "/" in fid or "\\" in fid or fid.startswith("."):
        raise Refused("no such file")
    p = (root / fid).resolve()
    if not p.is_relative_to(root) or not p.is_file():
        raise Refused("no such file")
    return p


def _short_name(name: str, room: int = 40) -> str:
    """A long name loses its middle, never its ending (report.xlsx stays a sheet)."""
    if len(name) <= room:
        return name
    stem, ext = os.path.splitext(name)
    if len(ext) > 12:                     # Not a real ending
        stem, ext = name, ""
    left = room - len(ext) - 2
    return f"{stem[:left - 10]}__{stem[-10:]}{ext}"


def store_put(eng: Path, store: str, name: str, raw: bytes) -> str:
    root = _store_dir(eng, store)
    # the name rides the id: basename it and jail the characters, so a
    # client-supplied '../..' or odd glyph can neither escape nor 500
    import re as _re
    safe = _re.sub(r"[^A-Za-z0-9._-]", "_",
                   os.path.basename(str(name).replace("\\\\", "/"))) or "file.bin"
    fid = f"{int(time.time())}-{binascii.b2a_hex(os.urandom(4)).decode()}-{_short_name(safe)}"
    p = root / fid
    p.write_bytes(raw)
    return fid


def upload(h, app, chat_id: str, body) -> None:
    """POST .../attachments — a base64 JSON blob becomes a chip + note."""
    name = str(body["name"])
    try:
        raw = base64.b64decode(str(body["b64"]), validate=True)
    except (binascii.Error, ValueError):
        raise Refused("b64 must be base64")
    if len(raw) > UPLOAD_MAX:
        h.answer(413, json.dumps({"error": "over 25 MB decoded",
                                  "code": 413}).encode(),
                 "application/json; charset=utf-8")
        return
    uid = store_put(Path(app.runtimes.eng), "attachments", name, raw)
    from .. import attach as A
    d = A.describe(store_get(Path(app.runtimes.eng), "attachments", uid))
    note = str(d.get("note") or d.get("kind") or "file")
    if d["kind"] == "image":
        note = "image"
    chip = f"[File · {name}]"
    h.answer(200, json.dumps({"id": uid, "chip": chip, "note": note}).encode(),
             "application/json; charset=utf-8")


def file_get(h, app, store: str, fid: str) -> None:
    """GET /api/v1/files/{store}/{id} — only inside the stores, only named."""
    p = store_get(Path(app.runtimes.eng), store, fid)
    if p is None:
        raise Refused("no such file")
    ext = p.suffix.lower()
    mime = _IMG_MIME.get(ext)
    headers = {}
    if mime is not None:
        headers["Content-Disposition"] = "inline"
    else:
        headers["Content-Disposition"] = f'attachment; filename="{p.name}"'
        mime = "application/octet-stream"
    h.answer(200, p.read_bytes(), mime, cache="no-store", headers=headers)


def complete_files(h, app, query) -> None:
    q = str(query.get("q", "") or "")
    ws = getattr(app, "workspace", None) or Path(app.runtimes.eng)
    if query.get("chat"):                    # A chat may work in its separate copy
        from .chats import _workspace_of
        ws = _workspace_of(app, str(query["chat"])) or ws
    from ..tui.complete import FileIndex
    kept = app.__dict__.setdefault("_file_indexes", {})
    idx = kept.get(str(ws))
    if idx is None:
        idx = FileIndex(ws)
        idx.refresh(force=True)
        kept[str(ws)] = idx
    items = []
    end = time.monotonic() + 2.0
    while not idx.files and time.monotonic() < end:
        time.sleep(0.05)                    # The background scan is fast
    for it in idx.match(q, limit=2000):
        items.append(it.label.lstrip("@").strip())
    if not q:
        with idx._lock:
            items = list(idx.files)[:2000]
    h.answer(200, json.dumps({"files": items}).encode(),
             "application/json; charset=utf-8")
