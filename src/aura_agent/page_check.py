"""page_check.py — when Aura looks at a page it made, and what it says of it.

Code decides: a page changed in this task is opened (page_look.py) before the
answer. What is wrong goes back to the model, twice at most; what Aura saw is
what the person is told — never the model's own word for it. page_look is also
a tool, for when the person says a page is broken.
"""
from __future__ import annotations

import base64
import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import page_look as PL
from .mediator import BlastRadius, ToolSpec

TRIES = 2                 # Times a broken page goes back to the model in one task
_SERVER_URL = re.compile(r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]):(\d{2,5})", re.I)
_ROOTED = re.compile(r"(?:src|href)\s*=\s*[\"']/(?!/)[^\"']+\.(?:m?js|css|tsx?|jsx)\b", re.I)
# Files nobody runs: a change to these needs no test
NOT_PROGRAMS = (".md", ".txt", ".rst", ".csv", ".tsv", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
                ".log", ".docx", ".xlsx", ".pptx", ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")


def on() -> bool:
    try:
        from .options import get
        return bool(get("assist.test_pages"))
    except Exception:                                    # noqa: BLE001
        return True


def ports(m) -> list[int]:
    """Ports of the servers Aura started that are still running, newest first."""
    out: list[int] = []
    for p in reversed(list(getattr(getattr(m, "_procs", None), "procs", {}).values())):
        if not p.running():
            continue
        found = [p.port] if p.port else [int(x) for x in _SERVER_URL.findall("\n".join(p.tail(200)))]
        out += [x for x in found if x and x not in out]
    return out


def _gives_page(url: str) -> bool:
    try:
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with direct.open(urllib.request.Request(url, headers={"Accept": "text/html"}), timeout=2) as r:
            return "html" in (r.headers.get("Content-Type") or "").lower()
    except (OSError, ValueError):
        return False


def _needs_server(page: Path, root: Path) -> bool:
    """Opened from disk this page would fail though nothing is wrong with it."""
    try:
        text = page.read_text(encoding="utf-8", errors="replace")[:400_000]
    except OSError:
        return False
    if "{%" in text or "<?php" in text or "<%" in text or _ROOTED.search(text):
        return True
    here = page.parent
    while True:
        try:
            scripts = json.loads((here / "package.json").read_text(encoding="utf-8")).get("scripts") or {}
            if any(k in scripts for k in ("dev", "start", "serve")):
                return True
        except (OSError, ValueError, AttributeError):
            pass
        if here == root or here == here.parent:
            return False
        here = here.parent


def _page_using(parts: list[Path], root: Path) -> Path | None:
    """The page that loads one of these scripts or styles."""
    for part in parts:
        for folder in (part.parent, *part.parent.parents):
            for page in sorted(folder.glob("*.htm*"))[:20]:
                try:
                    if part.name in page.read_text(encoding="utf-8", errors="replace")[:400_000]:
                        return page
                except OSError:
                    continue
            if folder == root or root not in folder.parents:
                break
    return None


def target(m, changed: list[str], root: Path) -> tuple[str, str, Path, str] | None:
    """(address, name, folder, why not) of the page this task changed. None when
    it changed no page; an address of "" says why it can't be opened."""
    files = [Path(c) if Path(c).is_absolute() else root / c for c in changed]
    files = [f for f in files if f.is_file()]
    pages = [f for f in files if f.suffix.lower() in PL.PAGE_ENDINGS]
    parts = [f for f in files if f.suffix.lower() in PL.PART_ENDINGS]
    if not pages and not parts:
        return None
    page = pages[-1] if pages else _page_using(parts, root)
    for port in ports(m):
        base = f"http://127.0.0.1:{port}/"
        if page is not None and root in page.parents:
            own = base + urllib.parse.quote(page.relative_to(root).as_posix())
            if _gives_page(own):
                return own, page.name, root, ""
        if _gives_page(base):
            return base, f"127.0.0.1:{port}", root, ""
    if page is None:
        return None
    folder = root if root in page.parents else page.parent
    if _needs_server(page, root):
        return "", page.name, folder, "this page needs its server, and none is running"
    return page.resolve().as_uri(), page.name, folder, ""


def open_page(m, url: str, folder: Path, *, click: bool, picture: bool, stop) -> dict:
    from . import netproxy
    from .sandbox import scrubbed_env
    from .tools.shell import _site_ok_for
    proxy = netproxy.get(_site_ok_for(m))
    return PL.look(url, folder, click=click, picture=picture, ports=ports(m), proxy=proxy.port,
                   env=scrubbed_env(), stop=stop)


def sees(m) -> bool:
    """The model in use can look at pictures (asked once, then remembered)."""
    from .model_facts import fact, model_key
    llm = getattr(m, "_main_llm", None)
    if llm is None:
        return False
    v = fact("vision", model_key(llm.p.base_url, llm.p.model))
    if v is None:
        from .image_paste import vision_check
        v = vision_check(type("L", (), {"llm": llm})())
    return v == "yes"


def keep_picture(root: Path, jpeg: bytes) -> str:
    folder = Path(root) / "artifacts" / "pages"
    folder.mkdir(parents=True, exist_ok=True)
    for old in sorted(folder.glob("page-*.jpg"))[:-19]:      # The last twenty are enough
        old.unlink(missing_ok=True)
    f = folder / f"page-{int(time.time() * 1000)}.jpg"
    f.write_bytes(jpeg)
    return str(f)


def facts(name: str, seen: dict) -> str:
    """What was seen, for the model."""
    out = [f"{name} opened in {seen['browser']}" + (", one click made" if seen["clicked"] else "") + "."]
    out += ["Errors: " + "; ".join(seen["errors"][:PL.MAX_ERRORS])] if seen["errors"] else ["No errors."]
    if any("ERR_FAILED" in e for e in seen["errors"]):
        out.append("(Opened from disk a page can't load script modules: use a plain script, or a server.)")
    if seen["notes"]:
        out.append("Also: " + "; ".join(seen["notes"][:4]) + ".")
    if seen["text"]:
        out.append("Text on it: " + re.sub(r"\s+", " ", seen["text"])[:160])
    return " ".join(out)


def said(seen: dict) -> str:
    """The line for the person."""
    how = f"opened in {seen['browser']}" + (" and clicked once" if seen["clicked"] else "")
    if seen["errors"]:
        return f"tested: {how}, still wrong: " + "; ".join(seen["errors"][:2])
    return f"tested: {how}, no errors"


def register(m, root: Path, store: Path, dispatch: dict) -> None:
    def page_look(args) -> str:
        from . import sandbox_os as SO
        ws = Path(getattr(m, "work_dir", None) or root).resolve()
        what = str(args.get("page") or "").strip()
        if not what:
            return "error: give page — a page file in the project, or the address of a server you started"
        is_url = what.lower().startswith(("http://", "https://"))
        if is_url:
            u = urllib.parse.urlsplit(what)
            try:
                known = (u.hostname or "") in PL._LOCAL and u.port in ports(m)
            except ValueError:
                known = False
            if not known:
                return ("error: page_look opens the project's pages and servers started with "
                        "process_start; read other pages with web_crawl")
            url, name, folder = what, u.netloc, ws
        else:
            f = Path(what) if Path(what).is_absolute() else ws / what
            f = f.resolve()
            homes = [ws, *(Path(d).resolve() for d in getattr(m, "outside_ok", ()) or ())]
            folder = next((h for h in homes if h in f.parents), None)
            if folder is None or not f.is_file() or f.suffix.lower() not in PL.PAGE_ENDINGS:
                return f"error: no page {what!r} in the project"
            url, name = f.as_uri(), f.name
        want = bool(args.get("picture")) and sees(m)
        try:
            seen = open_page(m, url, folder, click=not is_url, picture=want, stop=SO.stop_requested)
        except PL.Trouble as e:
            return f"not tested: {e}. Say so; don't say that it works"
        loop = getattr(m, "_loop", None)
        if loop is not None:
            loop._page_seen = (getattr(loop, "_last_change_seq", -1), name, seen)
            loop._page_shown = loop._page_shown or want
        out = facts(name, seen)
        if want and seen["jpeg"]:
            q = getattr(m, "_image_queue", None)
            if q is None:
                q = m._image_queue = []
            path = keep_picture(store, seen["jpeg"])
            q.append({"url": "data:image/jpeg;base64," + base64.b64encode(seen["jpeg"]).decode(), "path": path})
            out += " The picture comes in the next message."
        elif args.get("picture"):
            out += " No picture: this model can't see images."
        return out

    m.register(ToolSpec("page_look", BlastRadius.READ, lambda a: None), plan_safe=True)
    dispatch["page_look"] = page_look
