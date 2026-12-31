"""windows_part.py — Microsoft's Visual C++ runtime, offered when it's missing.

Persona finds the lessons that fit a task by their meaning; the package that
does it (onnxruntime) needs this Windows part, and a fresh Windows may not
have it. Without it Persona still runs, but matches lessons by their words.

After an answer, a card asks once per computer. Yes: winget installs it in the
background (Windows shows its own permission window) and Persona uses it at
once. Not now: never asked again — `aura doctor` still says it's missing and
`aura doctor --fix` adds it. Nobody to ask: nothing is asked or installed.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
from pathlib import Path

NAME = "Microsoft Visual C++ Runtime"
PAGE = "https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist"
WITHOUT = "Persona matches your saved lessons by their words, not by their meaning"
_FILES = ("msvcp140.dll", "msvcp140_1.dll")
_BUSY = threading.Lock()
_found = False                 # Once there, it stays there


def missing() -> bool:
    global _found
    if os.name != "nt" or _found:
        return False
    import ctypes
    try:
        for f in _FILES:
            ctypes.WinDLL(f)
    except OSError:
        return True
    _found = True
    return False


def needs_line() -> str:
    return (f"{NAME} is missing on this PC: {WITHOUT}. "
            "To add it: aura doctor --fix") if missing() else ""


def _command() -> list[str] | None:
    if not shutil.which("winget"):
        return None
    arch = "arm64" if os.environ.get("PROCESSOR_ARCHITECTURE", "").upper() == "ARM64" else "x64"
    return ["winget", "install", "-e", "--id", f"Microsoft.VCRedist.2015+.{arch}", "--source", "winget",
            "--silent", "--accept-package-agreements", "--accept-source-agreements"]


def install() -> tuple[bool, str]:
    """Install it and say how it went, in plain words. Waits until it's done."""
    if not missing():
        return True, f"{NAME} is already here"
    cmd = _command()
    if cmd is None:
        return False, f"Aura can't install {NAME} on this PC by itself. Get it from Microsoft: {PAGE}"
    if not _BUSY.acquire(blocking=False):
        return False, f"{NAME} is being installed already"
    from .paths import aura_home
    log = aura_home() / "logs" / "windows-part.log"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as f:
            subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                           timeout=900, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"{NAME} wasn't installed ({e}). You can get it from Microsoft: {PAGE}"
    finally:
        _BUSY.release()
    if missing():
        return False, (f"{NAME} wasn't installed (did Windows ask for permission and get a no?). "
                       f"Details: {log}. You can also get it from Microsoft: {PAGE}")
    import sys
    ground = sys.modules.get(f"{__package__}.pblock_engine.ground")
    if ground:
        ground._CACHE["orch"] = None                    # The next task loads Persona with it
    return True, f"{NAME} is installed. Persona now finds your lessons by their meaning"


def _asked_file() -> Path:
    from .paths import aura_home
    return aura_home() / "windows-part-asked"


def wanted() -> bool:
    """Is there something to ask about here?"""
    return missing() and not _asked_file().exists()


def maybe_offer(asker, tell) -> bool:
    """The card, once per computer. True when it was shown."""
    if asker is None or not wanted():
        return False
    by_itself = _command() is not None
    yes = "Yes, install it" if by_itself else "Yes, open Microsoft's page"
    try:
        pick = asker(f"This PC doesn't have the {NAME}, so {WITHOUT}. "
                     + ("Install it? (free, from Microsoft, about 25 MB; Windows asks for your permission)"
                        if by_itself else "Open Microsoft's download page? (free, about 25 MB)"), [yes, "Not now"])
    except Exception:                                    # noqa: BLE001
        return False
    try:
        _asked_file().parent.mkdir(parents=True, exist_ok=True)
        _asked_file().write_text("", encoding="utf-8")
    except OSError:
        pass
    if str(pick or "").split(" — ")[0] != yes:
        return True
    if by_itself:
        threading.Thread(target=lambda: tell(install()[1]), daemon=True).start()
    else:
        from .open_file import open_file
        open_file(PAGE)
    return True
