"""Static file serving from the built app folder with path jailing.

Plan 2.4: resolved path must stay inside the dist root; unknown app paths
get index.html (client-side routing); hashed assets immutable; index.html
and everything under /api is no-store; declared MIME types only.
"""

from __future__ import annotations

import re
import urllib.parse
from pathlib import Path

# hashed production assets (Vite-style `name-<fingerprint>.<ext>`)
_HASHED = re.compile(r"-[A-Za-z0-9_-]{8,}\.")

_MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json",
    ".txt": "text/plain; charset=utf-8",
}


class StaticRoot:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            # a source checkout without a build says so plainly (12.1 Hatch)
            raise FileNotFoundError(
                f"the app build is missing ({self.root}) — run `pnpm build` in web/")

    def inside(self, raw_path: str) -> Path | None:
        """URL path → a file inside the root, or None when it escapes.

        The traversal check runs on the DECODED segments (normpath would have
        swallowed `..` before we could see it); a backslash is not a URL
        separator but IS a Windows one — always refused; the resolved path
        still has to live under the root.
        """
        decoded = urllib.parse.unquote(raw_path.split("?", 1)[0])
        segs = [s for s in decoded.split("/") if s not in ("", ".")]
        if any(s == ".." for s in segs) or "\\" in decoded:
            return None
        rel = "/".join(segs)
        try:
            p = (self.root / rel).resolve()
        except (OSError, RuntimeError):
            return None
        if p != self.root and self.root not in Path(p).parents:
            return None
        return p

    def serve_file(self, h, path: Path) -> None:
        ext = path.suffix.lower()
        body = path.read_bytes()
        mime = _MIME.get(ext)
        if mime is None:
            mime = "application/octet-stream"
        if ext == ".html":
            cache = "no-store"
        elif _HASHED.search(path.name):
            cache = "public, max-age=31536000, immutable"
        else:
            cache = "no-cache"
        h.answer(200, body, mime, cache=cache)

    def serve(self, h, raw_path: str) -> None:
        """GET (or HEAD) of an app path. Everything not a file gets index.html."""
        p = self.inside(raw_path)
        if p is None:
            h.answer(404, b'{"error": "not found", "code": 404}',
                     "application/json; charset=utf-8")
            return
        if p.is_dir():
            p = p / "index.html"
        if p.is_file():
            self.serve_file(h, p)
            return
        # unknown app path → the index (client-side routing)
        index = self.root / "index.html"
        if not index.is_file():
            h.answer(404, b'{"error": "not found", "code": 404}',
                     "application/json; charset=utf-8")
            return
        self.serve_file(h, index)
