"""switch.py — opening another project or profile for the app window.

Every project of a profile has its own running app (launch.core_dir). Moving a
window there means: reuse that app or start it, then hand the window a fresh
one-time sign-in address. It runs as its own short program because the profile
is chosen once per process (AURA_PROFILE), and because a folder window may only
be opened from a program's main thread on macOS.

  python -m aura_agent.uiserver.switch open --dir <folder>
  python -m aura_agent.uiserver.switch open --last     the folder used last
  python -m aura_agent.uiserver.switch pick [start]    the computer's folder window
  python -m aura_agent.uiserver.switch close           end this profile's unused apps

Prints one JSON line.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

STARTED_BY_SWITCH = "AURA_APP_SWITCHED"


def last_folder() -> Path:
    """Where this profile worked last, else its no-project notebook."""
    from ..paths import no_project_dir, workspace_for
    from ..session_store import list_all_sessions
    for row in list_all_sessions():
        folder = workspace_for(Path(row["root"]))
        if folder.is_dir():
            return folder
    folder = no_project_dir()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def open_here(folder: Path) -> str:
    from ..runtime.shared_service import SharedCore
    os.environ[STARTED_BY_SWITCH] = "1"
    core = SharedCore(profile_name=None, workspace=folder).connect()
    code = core.json("POST", "/api/v1/open-code", {})["code"]
    return f"http://127.0.0.1:{core.port}/open?code={code}"


def main(argv: list[str]) -> int:
    try:
        if argv[:1] == ["pick"]:
            from ..outside import pick_folder
            chosen = pick_folder(Path(argv[1]) if len(argv) > 1 else None,
                                 title="Open a folder as a project")
            out = {"folder": str(chosen) if chosen else ""}
        elif argv[:1] == ["pick-pblock"]:
            from ..outside import pick_file, pick_folder
            chosen = (pick_file("Choose a pblock", [("Pblock", "*.zip *_store.jsonl *_embeddings.npy"),
                                                    ("All files", "*.*")])
                      if argv[1:] == ["file"] else pick_folder(title="Choose the pblock's folder"))
            out = {"path": str(chosen) if chosen else ""}
        elif argv == ["close"]:
            from ..session_store import notebooks
            from ..uiapi.projects import close_app
            out = {"closed": all([close_app(nb) for nb in notebooks()])}
        elif argv[:2] == ["open", "--last"]:
            out = {"url": open_here(last_folder())}
        elif argv[:2] == ["open", "--dir"] and len(argv) == 3:
            out = {"url": open_here(Path(argv[2]))}
        else:
            out = {"error": "usage: switch open --dir <folder> | open --last | pick [start] | pick-pblock folder|file | close"}
    except Exception as e:                       # noqa: BLE001 - the window shows it
        out = {"error": str(e)[:300] or type(e).__name__}
    print(json.dumps(out), flush=True)
    return 0 if "error" not in out else 1


def run(args: list[str], *, profile: str, timeout: float | None) -> dict:
    """Run one of the above for `profile` and read its answer."""
    env = {**os.environ, "AURA_PROFILE": profile, "PYTHONUTF8": "1"}
    env.pop("AURA_CORE_STARTUP_RESERVATION", None)
    kwargs = {"creationflags": 0x08000000} if os.name == "nt" else {}
    try:
        done = subprocess.run([sys.executable, "-m", "aura_agent.uiserver.switch", *args],
                              stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              env=env, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired:
        return {"error": "it took too long to open — try again"}
    except OSError as e:
        return {"error": str(e)[:300]}
    for line in reversed(done.stdout.splitlines()):
        try:
            answer = json.loads(line)
        except ValueError:
            continue
        if isinstance(answer, dict):
            return answer
    return {"error": "Aura could not open it"}


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
