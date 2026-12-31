"""Open a file in the person's own program (Word, Excel, a picture viewer...).

DOCS is the list a button may open: documents and pictures only. A script or a
program is never opened this way, because on Windows "open" means "run" for them.

A command that only opens something (`start "" page.html`, `open x.pdf`,
`xdg-open .`) comes here too: started as a command, the browser would be stopped
with it, or never reach the screen from the safe box.
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

DOCS = frozenset((
    ".docx", ".xlsx", ".pptx", ".pdf", ".csv", ".txt", ".md", ".ics",
    ".png", ".jpg", ".jpeg", ".gif", ".webp"))


# What a command may open: also pages, which show in the browser
PAGES = frozenset((".html", ".htm", ".svg"))
_OPENERS = ("start", "explorer", "explorer.exe", "open", "xdg-open", "wslview",
            "start-process", "invoke-item", "ii")
_LOCAL_URL = re.compile(r"https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?(/|\?|#|$)", re.I)


def asked_to_open(cmd: str, cwd: str) -> str:
    """The one file, folder or page this command only opens, else ""."""
    c = cmd.strip()
    if m := re.match(r"(?:cmd(?:\.exe)?\s+/c|(?:powershell|pwsh)(?:\.exe)?(?:\s+-noprofile)?\s+(?:-command|-c))\s+(.+)$",
                     c, re.I | re.S):
        c = m.group(1).strip()
        if len(c) > 1 and c[0] == c[-1] == '"' and re.match(r"[\w-]+\s", c[1:]):
            c = c[1:-1].strip()
    if "\n" in c:
        return ""
    try:
        lexer = shlex.shlex(c, posix=True, punctuation_chars="|&;<>()")
        lexer.whitespace_split, lexer.escape, lexer.commenters = True, "" if os.name == "nt" else "\\", ""
        words = list(lexer)
    except ValueError:
        return ""
    if len(words) < 2 or words[0].lower() not in _OPENERS:
        return ""
    rest = words[1:]
    if words[0].lower() == "start" and len(rest) == 2 and re.match(r'start\s+"', c, re.I):
        rest = rest[1:]                              # start "title" file
    if len(rest) != 1 or not rest[0] or rest[0].startswith("-"):
        return ""
    what = rest[0]
    if re.match(r"https?://", what, re.I):
        return what
    if re.match(r"file:", what, re.I):
        from urllib.request import url2pathname
        what = url2pathname(re.sub(r"^file:(//(localhost)?)?", "", what, flags=re.I))
    try:
        p = (Path(cwd) / os.path.expanduser(os.path.expandvars(what))).resolve()
        if p.is_dir() or (p.is_file() and p.suffix.lower() in DOCS | PAGES):
            from .outside import never_reason
            return "" if never_reason(p) else str(p)
    except (OSError, ValueError):
        pass
    return ""


def is_url(target: str) -> bool:
    return bool(re.match(r"https?://", target, re.I))


def on_this_computer(target: str) -> bool:
    """A file, a folder, or a page this computer serves itself."""
    return not is_url(target) or bool(_LOCAL_URL.match(target))


def is_doc(path) -> bool:
    return Path(str(path)).suffix.lower() in DOCS


def _start(argv: list[str]) -> subprocess.Popen:
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


def _hand_over(argv: list[str]) -> str:
    """Give it to the system's opener. It ends at once when it can't open it;
    one still busy after a moment is showing it."""
    try:
        code = _start(argv).wait(timeout=2)
    except subprocess.TimeoutExpired:
        return ""
    return f"this computer has no program that opens it ({argv[0]} said no)" if code else ""


def open_file(path) -> str:
    """Open it; "" when it went well, else the reason in plain words."""
    p = str(path) if is_url(str(path)) else str(Path(path).resolve())
    try:
        if os.name == "nt":
            try:
                os.startfile(p)                      # type: ignore[attr-defined]
            except OSError as error:
                if getattr(error, "winerror", None) != 1155:
                    raise
                # no program is set for this kind of file: let Windows ask which
                _start(["rundll32.exe", "shell32.dll,OpenAs_RunDLL", p])
            return ""
        if sys.platform == "darwin":
            return _hand_over(["open", p])
        for tool in ("wslview", "xdg-open"):
            if shutil.which(tool):
                return _hand_over([tool, p])
    except OSError as error:
        return f"this computer could not open it ({error.strerror or type(error).__name__})"
    return "no program on this computer can open files from here"
