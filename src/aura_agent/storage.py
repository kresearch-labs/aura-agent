"""storage.py — what Aura's own footprint looks like, and gentle brooms.

Two piles: knowledge (chats, memories) is kept forever and is never swept;
exhaust (cache, logs, temp) is swept only when the user opts in, only after
days untouched, and every sweep reports what went. Measuring deletes nothing.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

# Exhaust corners: derived data Aura can rebuild. Knowledge corners
# (projects, engagement) are NEVER listed here.
EXHAUST_DIRS = ("cache", "logs", "tmp", "pblocks", "run")


def _tree_size(root: Path) -> int:
    total = 0
    try:
        for p in root.rglob("*"):
            try:
                if p.is_file():
                    total += p.stat().st_size
            except OSError:
                continue
    except OSError:
        pass
    return total


def human(n: float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TB"


def corners(home=None, profile=None) -> dict:
    """Byte size per corner of the aura home, biggest spending labeled."""
    from .paths import aura_home, profile_dir
    home = Path(home or aura_home())
    prof = Path(profile or profile_dir())
    sizes = {
        "Chats": _tree_size(prof / "projects")
        + _tree_size(prof / "engagement" / "sessions"),
        "Memories": _tree_size(prof / "engagement" / "memories"),
        "Skills": _tree_size(prof / "skills"),
        "Runtime": sum(_tree_size(home / d)
                       for d in ("python", "bin", "releases", "tools")),
        "Cache": _tree_size(home / "cache"),
        "Logs": _tree_size(home / "logs"),
        "Temp": sum(_tree_size(home / d) for d in ("tmp", "pblocks", "run")),
    }
    return sizes


def biggest_chats(profile=None, n: int = 5) -> list:
    """The n largest chat files: [(name, bytes)], largest first."""
    from .paths import profile_dir
    prof = Path(profile or profile_dir())
    found = []
    for base in (prof / "projects", prof / "engagement" / "sessions"):
        try:
            for p in base.rglob("*.jsonl"):
                if p.is_file():
                    found.append((str(p.relative_to(prof)), p.stat().st_size))
        except OSError:
            continue
    found.sort(key=lambda t: -t[1])
    return found[:n]


def sweepable_bytes(home=None) -> int:
    """What a sweep could free right now (exhaust corners only)."""
    from .paths import aura_home
    home = Path(home or aura_home())
    return sum(_tree_size(home / d) for d in EXHAUST_DIRS)


def exhaust_files(home, days: float) -> list:
    """Files under the exhaust corners untouched for `days`:
    [(path, size, mtime)], oldest first. THE one selector — both sweep()
    and preview() pick from it, so a preview always agrees with a sweep."""
    cutoff = time.time() - days * 86400
    out = []
    for name in EXHAUST_DIRS:
        root = Path(home) / name
        if not root.is_dir():
            continue
        for f in root.rglob("*"):
            try:
                if not f.is_file():
                    continue
                st = f.stat()
                if st.st_mtime <= cutoff:
                    out.append((f, st.st_size, st.st_mtime))
            except OSError:
                continue
    out.sort(key=lambda t: t[2])
    return out


def preview(home=None, profile=None, days: float = 0.0) -> list:
    """What a sweep WOULD remove right now — touches nothing. Report lines; None
    days falls back to the setting when armed, else 30.
    """
    from .paths import aura_home
    from .options import get
    home = Path(home or aura_home())
    if not days or days <= 0:
        try:
            days = float(get("storage.sweep_days") or 0)
        except Exception:                          # noqa: BLE001
            days = 0
        if days <= 0:
            days = 30.0                            # Preview works even when off
    files = exhaust_files(home, days)
    if not files:
        return [f"nothing untouched for {int(days)} days — a sweep "
                "today would free 0 B."]
    total = sum(sz for _, sz, _ in files)
    out = [f"a sweep at {int(days)} days untouched would remove "
           f"{len(files)} file{'s' if len(files) != 1 else ''} "
           f"— freeing about {human(total)}:"]
    for f, sz, _ in files[-10:]:                   # The 10 oldest first
        try:
            rel = f.relative_to(home)
        except ValueError:
            rel = f
        out.append(f"  {human(sz):>10}  {rel}")
    if len(files) > 10:
        out.append(f"  ... and {len(files) - 10} more")
    return out


def sweep(home=None, profile=None, days: float = 0.0) -> list:
    """Remove files under the exhaust corners untouched for `days`.
    Knowledge corners are never on this path. Returns report lines."""
    from .paths import aura_home, profile_dir
    home = Path(home or aura_home())
    prof = Path(profile or profile_dir())          # Kept for future scoping
    del prof
    if not days or days <= 0:
        return []                                  # 0 = the sweeper is off
    gone = freed = 0
    for f, size, _ in exhaust_files(home, days):
        try:
            f.unlink()
            gone += 1
            freed += size
        except OSError:
            continue
    if not gone:
        return []
    return [f"swept {gone} old file{'s' if gone != 1 else ''} from "
            f"cache/logs/temp — freed {human(freed)}"]


def disk_report(free: float, total: float, sweepable: float = 0.0) -> list:
    """Plain lines when the disk is low; empty when it is healthy.
    Honest by construction: the estimate is measured, and when sweeping
    cannot meaningfully help, the answer says so."""
    if not total or total <= 0 or free is None or free < 0:
        return []
    target = max(2 * 1024 ** 3, total * 0.10)
    if free >= target:
        return []
    out = [f"Aura's disk is getting tight: {human(free)} free "
           f"({human(total - free)} short of comfortable)."]
    if sweepable >= target / 10:
        out.append(f"a sweep of Aura's own temp space could free about "
                   f"{human(sweepable)} right now — /storage shows what, "
                   f"/storage sweep on arms it.")
    else:
        out.append("Aura's own sweepable space is far less than that — "
                   "sweeping won't fix this; something else is filling "
                   "the disk.")
    return out


# ------------------------------------------------- startup wrappers --------
# (called once per launch from repl.py; never allowed to block a start)

def sweep_if_enabled() -> list:
    try:
        from .options import get
        days = float(get("storage.sweep_days") or 0)
    except Exception:                              # noqa: BLE001
        return []
    if days <= 0:
        return []
    return sweep(None, None, days)


def warn_low_disk() -> list:
    try:
        from .paths import aura_home
        u = shutil.disk_usage(Path(aura_home()))
        return disk_report(u.free, u.total, sweepable_bytes(aura_home()))
    except Exception:                              # noqa: BLE001
        return []
