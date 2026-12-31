"""lifecycle.py — `aura update` and `aura uninstall`.

Update: from a release (checked against its SHA256SUMS) or a folder, with the
uv the installer placed (install.json says where) — updater.py does the work;
Windows finishes after Aura closes, nothing for the user to run.

Uninstall: removes the launcher, the venv, the repo clone, and (optionally,
with --purge) engagement data under AURA_HOME / ~/.aura. Always prints what it
deleted and what it kept.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path


def _aura_home() -> Path:
    from .paths import aura_home
    return aura_home()


def _launcher() -> Path:
    return Path.home() / ".local" / "bin" / "aura"


def _repo_dir() -> Path:
    return _aura_home() / "aura-agent"


def _venv() -> Path:
    return _aura_home() / "venv"


def layout() -> dict | None:
    """What the installer recorded (install.json), or None (pip / source)."""
    import json
    try:
        # Windows PowerShell 5.1 writes UTF-8 with a BOM
        return json.loads((_aura_home() / "install.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def add_extra_command(extra: str) -> str:
    """The one command that adds an optional part (web, pdf, vault) to this copy
    of Aura. An installed copy lives in its own environment that pip can't reach,
    so it is the installer again, with the part added (data and settings stay);
    a pip or source install uses pip."""
    lay = layout()
    if lay and lay.get("method") == "uv-tool":
        have = [e for e in str(lay.get("extras") or "").split(",") if e]
        parts = ",".join(dict.fromkeys(have + [extra]))
        base = f"https://github.com/{lay.get('repo') or 'kresearch-labs/aura-agent'}/releases/latest/download"
        if os.name == "nt":
            return f"& ([scriptblock]::Create((irm {base}/install.ps1))) -Extras {parts}"
        return f"curl -fsSL {base}/install.sh | sh -s -- --extras={parts}"
    return f"pip install 'aura-agent[{extra}]'"


def _uv_env(lay: dict) -> dict:
    env = dict(os.environ)
    env.update({"UV_TOOL_DIR": lay.get("tool_dir", ""), "UV_TOOL_BIN_DIR": lay.get("bin_dir", ""),
                "UV_PYTHON_INSTALL_DIR": lay.get("python_dir", ""), "UV_PYTHON_INSTALL_BIN": "0",
                "UV_CACHE_DIR": lay.get("cache_dir", "")})
    return {k: v for k, v in env.items() if v != ""}


def running_for_update() -> tuple[list[dict], bool]:
    """Every other running piece of Aura (chats, services) and whether the team
    hub is up — all of it closes before an update installs."""
    from . import running as R
    rows = R.entries(include_self=False)
    hub_up = False
    try:
        from . import teams_server as TS
        hub_up = TS.running() and not any(r.get("kind") == "hub" for r in rows)
    except Exception:                                    # noqa: BLE001
        pass
    return rows, hub_up


def describe_running(rows: list[dict], hub_up: bool) -> list[str]:
    from . import running as R
    return [R.describe(r) for r in rows] + (["team hub"] if hub_up else [])


def close_for_update(rows: list[dict], hub_up: bool, out=print) -> None:
    """Close every other piece of Aura (open chats save and close; services
    stop) and note the services, to start them again after the update."""
    from . import running as R
    from .updater import restart_file
    again = [{k: v for k, v in r.items() if k != "pid"} for r in rows if r.get("kind") != "chat"]
    if hub_up:
        again.append({"kind": "hub"})
    restart_file().write_text(json.dumps(again), encoding="utf-8")
    if not rows and not hub_up:
        return
    for r in rows:
        R.ask_stop(int(r["pid"]))
    if any(r.get("kind") == "chat" for r in rows):
        out("  asking the open chats to save and close…")
    left = R.wait_gone([int(r["pid"]) for r in rows], timeout=30.0)
    for pid in left:
        R.force_stop(pid)
    if left:
        out(f"  {len(left)} didn't close in time and were stopped")
    if hub_up:
        try:
            from . import teams_server as TS
            TS.stop()
        except Exception:                                # noqa: BLE001
            pass
    out("  ✓ everything else of Aura is closed")


def cmd_update(from_dir: str | None = None, check_only: bool = False,
               rollback: bool = False, assume_yes: bool = False, ask=input,
               finish: bool = False, to: str | None = None) -> int:
    """`aura update` (the same steps run when you ask Aura in the chat).

    From a release (installed by the installer from GitHub): read the
    release's SHA256SUMS, say what's new, and only on a yes download the
    package, check its SHA-256, install it. --check only looks;
    --rollback goes back to the newest kept older package. --from FOLDER
    or a git checkout install that folder. --beta / --stable choose which
    versions come from now on (kept once the check worked, and only with
    the update when there is one). Nothing installs while Aura runs:
    every other open chat and service is listed and closes first, on a yes.
    The new version is started once to check it; if it doesn't start, the
    version from before is put back by itself; then the services start again.
    Windows: that happens the moment this Aura exits. Your data and settings
    stay (settings files only hold what you changed). --finish (used by the
    Windows helper): start again the services closed for the update."""
    import sys
    from . import __version__
    from . import updater as U
    if finish:
        for line in U.finish_restart():
            print("  " + line)
        return 0
    lay = layout()
    print()
    if not lay or lay.get("method") != "uv-tool":
        print("update : this Aura wasn't installed by Aura's installer, so it can't update itself")
        print("  (a pip install updates with pip; a container with a newer image)")
        return 1

    def yes(q: str) -> bool:
        if assume_yes:
            return True
        if not sys.stdin.isatty():
            print("  ✗ not changed — no terminal to ask; add --yes to confirm")
            return False
        try:
            return ask(q).strip().lower() in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            return False

    def done(res: dict) -> int:
        print(("  ✓ " if res["ok"] else "  ✗ ") + res["message"])
        return 0 if res["ok"] else 1

    def make_room() -> bool:
        """Everything else of Aura closes before anything installs — on a yes."""
        rows, hub_up = running_for_update()
        if rows or hub_up:
            print("  to update, these close first:")
            for line in describe_running(rows, hub_up):
                print("    " + line)
            if not yes("  close all of them and update? (open chats save first) [y/N] "):
                print("nothing changed — nothing was closed or installed.")
                return False
        close_for_update(rows, hub_up)
        return True

    if rollback:
        t = U.rollback_target()
        if not t:
            print(f"update : no earlier version is kept here (this is {__version__})")
            return 1
        v, wheel = t
        print(f"go back : {__version__} → {v}  (the package kept from before, checksum still matches)")
        if not yes(f"go back to {v}? [y/N] "):
            print("nothing changed.")
            return 1
        if not make_room():
            return 1
        return done(U.install(wheel, v, lay, verb="went back"))

    if from_dir or lay.get("kind") in ("folder", None, "") and not to and not os.environ.get("AURA_RELEASE_URL"):
        src = Path(from_dir or lay.get("source", "")).expanduser().resolve()
        if not (src / "pyproject.toml").exists():
            if from_dir:
                print(f"update : ✗ no Aura at {src}")
                return 1
        else:
            if (src / ".git").exists() and not from_dir:
                print("→ getting the latest source (git pull)...")
                r = subprocess.run(["git", "-C", str(src), "pull", "--ff-only"],
                                   capture_output=True, text=True, encoding="utf-8", errors="replace")
                if r.returncode != 0:
                    print("  ✗ git pull failed:", (r.stderr or r.stdout).strip()[:300])
                    return 1
                print("  ✓", ((r.stdout or "").strip().splitlines() or ["up to date"])[0])
            if check_only:
                print(f"update : installed from the folder {src}")
                return 0
            if not make_room():
                return 1
            print(f"→ installing Aura from {src} ...")
            res = U.install(src, "the folder's version", lay)
            if res["ok"] and from_dir:
                import json
                lay2 = layout() or lay
                lay2.update({"kind": "folder", "source": str(src)})
                (_aura_home() / "install.json").write_text(json.dumps(lay2, indent=1), encoding="utf-8")
            return done(res)

    switch = to if to and to != U.path(lay) else None
    info = U.check(dict(lay, channel=to) if to else lay)
    if not info["ok"]:
        print(f"update : ✗ {info['error']}")
        return 1
    if not info["newer"]:
        if switch and not check_only:
            U.set_path(switch)
            print(f"update : from now on you get {switch} versions ✓")
        print(f"update : {U.nothing_newer(info)} ✓")
        return 0
    print(f"update : Aura {__version__} → {info['latest']}")
    print(f"  from : {info['base']}")
    print("  check: the package's SHA-256 against the release's SHA256SUMS, before anything is installed")
    print("  stays: your chats, settings, keys and projects")
    if switch:
        print(f"  after: you get {switch} versions from now on")
    if check_only:
        return 0
    if not yes(f"update to {info['latest']}? [y/N] "):
        print("nothing changed.")
        return 1
    try:
        wheel = U.download(info)
    except Exception as e:                               # noqa: BLE001
        print(f"  ✗ {e}")
        return 1
    print(f"  ✓ checked (SHA-256): {wheel.name}")
    if not make_room():
        return 1
    if switch:
        lay = U.set_path(switch)
    return done(U.install(wheel, info["latest"], lay))


def _remove_after_exit(paths: list[Path], detach=None) -> None:
    """Windows: delete these once this process has exited."""
    import tempfile
    lines = ["@echo off", f"set PID={os.getpid()}",
             ":wait",
             'tasklist /FI "PID eq %PID%" 2>nul | find "%PID%" >nul && (timeout /t 1 /nobreak >nul & goto wait)',
             "timeout /t 1 /nobreak >nul"]
    for p in paths:
        lines.append(f'rmdir /s /q "{p}" 2>nul' if p.is_dir() else f'del /f /q "{p}" 2>nul')
    lines.append('del /f /q "%~f0"')
    f = Path(tempfile.gettempdir()) / f"aura-uninstall-{os.getpid()}.cmd"
    f.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    if detach is None:
        from .updater import detach    # Outlives Aura (leaves the launcher's job)
    detach(["cmd", "/c", str(f)])


def _keychain_entries() -> list[tuple[str, str]]:
    """(service, name) of every key a work profile put in the system
    keychain — they live outside the Aura folder, so deleting the folder
    leaves them behind."""
    out: list[tuple[str, str]] = []
    try:
        from .workprofiles import names as profile_names
        from .paths import profile_dir
        for prof in profile_names():
            meta_p = profile_dir(prof) / "keystore.json"
            try:
                import json
                meta = json.loads(meta_p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if meta.get("backend") == "keyring":
                out += [(f"aura:{prof}", n) for n in meta.get("names") or []]
    except Exception:                              # noqa: BLE001
        pass
    return out


def cmd_uninstall(purge: bool = False, assume_yes: bool = False,
                  ask=input) -> int:
    """Removes the program parts only (launcher, venv, source clone,
    Aura's own bin). The user's data — chats, memory, model setups, keys,
    settings — stays unless --purge, and --purge says exactly what goes
    and asks first (typed 'delete'; --yes for scripts)."""
    import sys
    home_root = _aura_home()
    data_home = Path(os.environ.get("AURA_DATA_HOME", str(home_root)))
    program = [("launcher", _launcher()), ("source clone", _repo_dir()),
               ("venv", _venv()), ("Aura's tools", home_root / "bin")]
    lay = layout()
    if lay and lay.get("method") == "uv-tool":
        # what the installer put in place (install.json)
        exe = Path(lay.get("bin_dir", "")) / ("aura.exe" if os.name == "nt" else "aura")
        program += [("the aura command", exe),
                    ("Aura's environment", Path(lay.get("tool_dir", "") or home_root / "tools")),
                    ("Aura's Python", Path(lay.get("python_dir", "") or home_root / "python")),
                    ("download cache", Path(lay.get("cache_dir", "") or home_root / "cache")),
                    ("install record", home_root / "install.json")]
        program = list(dict.fromkeys(program))
    # the background runner setup may have installed (it would keep
    # starting a program that is gone)
    try:
        from .setup_steps import runner_file, runner_kind
        rf = runner_file(runner_kind())
        if rf is not None:
            program.append(("background runner", rf))
    except Exception:                              # noqa: BLE001
        pass
    present = [(lbl, p) for lbl, p in program if p.exists()]
    keys = _keychain_entries() if purge else []

    print()
    print("this will remove:")
    for lbl, p in present:
        print(f"  • {lbl}: {p}")
    if purge:
        for d in dict.fromkeys([home_root, data_home]):
            if d.exists():
                print(f"  • ALL your Aura data: {d}  (chats, memory, model "
                      "setups, keys, settings)")
        if keys:
            print(f"  • {len(keys)} key(s) in the system keychain")
    if not present and not purge:
        print("  (no program parts found — Aura may have been installed "
              "with pip; remove it with: pip uninstall aura-agent)")
        print(f"your data stays in {data_home}")
        return 0
    if not assume_yes:
        word = "delete" if purge else "yes"
        if not sys.stdin.isatty():
            print("✗ not removed — no terminal to ask; add --yes to confirm")
            return 1
        try:
            ans = ask(f"type '{word}' to go ahead: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            ans = ""
        if ans != word:
            print("nothing removed.")
            return 1

    # Everything still needed is loaded BEFORE anything is deleted: on Windows
    # the folders below hold this very program, and a half-deleted package
    # can't import the rest of itself
    from .updater import detach
    try:
        import keyring
    except Exception:                              # noqa: BLE001
        keyring = None
    running = []
    for r in (sys.prefix, sys.base_prefix, sys.executable, Path(__file__).parent):
        try:
            running.append(Path(r).resolve())
        except OSError:
            pass

    def in_use(p: Path) -> bool:
        """Windows: a folder holding the running Aura is removed after it exits."""
        if os.name != "nt":
            return False
        try:
            rp = p.resolve()
        except OSError:
            return False
        return any(r == rp or rp in r.parents for r in running)

    removed, kept = [], []
    if any(lbl == "background runner" for lbl, _ in present):
        try:
            from .setup_steps import EXEC, runner_kind, stop_commands
            for argv in stop_commands(runner_kind()):
                EXEC(argv)
        except Exception:                          # noqa: BLE001
            pass
    later = []                      # Windows: files in use by this very run
    for lbl, p in present:
        if in_use(p):
            later.append((lbl, p))
            continue
        try:
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
            removed.append(f"{lbl}: {p}")
        except OSError as e:
            if os.name == "nt":
                later.append((lbl, p))
            else:
                kept.append(f"{lbl}: {p} (could not remove: {e})")
    if later:
        # Windows won't delete the running aura.exe / its Python — a small
        # helper removes them a few seconds after Aura closes
        _remove_after_exit([p for _, p in later], detach)
        removed += [f"{lbl}: {p} (removed a few seconds after Aura closes)" for lbl, p in later]
    if purge:
        if keys:
            gone = 0
            try:
                for svc, n in keys:
                    try:
                        keyring.delete_password(svc, n)
                        gone += 1
                    except Exception:              # noqa: BLE001
                        pass
            except Exception:                      # noqa: BLE001
                pass
            removed.append(f"{gone} key(s) from the system keychain")
            if gone < len(keys):
                kept.append(f"{len(keys) - gone} keychain key(s) (could not "
                            "remove — see your OS keychain, service 'aura:…')")
        for d in dict.fromkeys([home_root, data_home]):
            if d.exists() and in_use(d):
                _remove_after_exit([d], detach)
                removed.append(f"data: {d} (removed a few seconds after Aura closes)")
                continue
            if d.exists():
                try:
                    shutil.rmtree(d)
                    removed.append(f"data: {d}")
                except OSError as e:
                    if os.name == "nt":            # Files in use by this run
                        _remove_after_exit([d], detach)
                        removed.append(f"data: {d} (the rest removed a few seconds "
                                       "after Aura closes)")
                    else:
                        kept.append(f"data: {d} (could not remove: {e})")
    else:
        kept.append(f"your data: {data_home}  — delete it too with "
                    "'aura uninstall --purge'")

    print()
    if removed:
        print("removed:")
        for r in removed:
            print(f"  • {r}")
    if kept:
        print("kept:")
        for k in kept:
            print(f"  • {k}")
    print()
    print("Aura uninstalled." if removed else "Nothing to uninstall.")
    return 0
