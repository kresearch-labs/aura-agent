"""connect.py — In-chat provider switcher.

Bare `/connect` in chat: scans local endpoints, lists saved profiles with live
status, numbered picker → hot-swaps the provider (same path as `/profile
<name>`: LLMClient rebuild + ctx re-probe + persisted active).

`/connect <partial>` non-interactive: switches to the first profile whose name
contains <partial> (case-insensitive) — scriptable.
"""
from __future__ import annotations

from .profile_store import active_name, list_profiles
from .setup import fetch_all


def list_connectable() -> list[tuple[str, dict, str]]:
    """[(name, cfg, status)] for every profile; status from a live ping."""
    out = []
    act = active_name()
    profiles = list_profiles()
    seen = fetch_all([(c.get("base_url", ""), c.get("api_key")) for c in profiles.values()])
    for name, cfg in profiles.items():
        ok, models, err, code = seen[(cfg.get("base_url", ""), cfg.get("api_key"))]
        if ok:
            status = f"live · {len(models)} model(s)"
        elif code in (401, 403):
            status = "needs API key"
        else:
            status = "unreachable"
        mark = "→" if name == act else " "
        out.append((f"{mark}{name}", cfg, status))
    return out


def pick_by_prefix(fragment: str) -> str | None:
    frag = fragment.lower()
    for name in list_profiles():
        if frag in name.lower():
            return name
    return None
