"""Aura routes: update, setup, import, health, gateway, licences, quit —
plus the panel's one-liners: environment line (B.10.8) and team state (B.10.9).
"""

from __future__ import annotations

import json

from pathlib import Path


def _json(h, code: int, payload: dict) -> None:
    h.answer(code, json.dumps(payload, default=str).encode("utf-8"),
             "application/json; charset=utf-8")


def _workspace(app) -> Path | None:
    ws = getattr(app, "workspace", None)
    if ws is not None:
        return Path(ws)
    if app.runtimes is not None:
        from .. import paths
        return paths.workspace_for(Path(app.runtimes.eng))
    return None


def environment(h, app) -> None:  # GET environment — project_checks.environment_line
    from ..project_checks import environment_line
    ws = _workspace(app)
    _json(h, 200, {"line": environment_line(ws) if ws is not None else ""})


def team_status(h, app, fresh: bool = False) -> None:  # GET team/status — teams_ui.snapshot (B.10.9)
    from ..teams_ui import refresh_now, snapshot, status_mark
    try:
        if fresh:                             # Refresh was pressed: look again now
            refresh_now()
        data = snapshot("")
        # A non-empty producer snapshot means this Aura is configured for a
        # team; `online` remains the independent live-hub observation.
        data = {**data, "connected": status_mark(data) is not None}
        # The finished Teams app lives on the hub; the desktop only opens it,
        # exactly like the terminal's /team chat (never a non-web address).
        if data["connected"]:
            from .. import teams
            cfg = teams.load_config() or {}
            own = cfg.get("aura_team") or {}
            if own.get("team"):
                data["name"] = str(own["team"])
            base = teams.app_base(cfg)
            if base:
                data["app_url"] = f"{base}#/chat"
                data["app_note"] = teams.app_note(cfg)
                if own.get("url") and not cfg.get("hub_url"):   # Its board has a page per task
                    data["task_url"] = f"{base}#/board/"
    except Exception as e:                    # noqa: BLE001 - teams off is the normal case
        data = {"connected": False, "note": f"Aura couldn't read it ({type(e).__name__})"}
    _json(h, 200, {"team": data})
