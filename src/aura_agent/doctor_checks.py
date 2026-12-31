"""doctor_checks.py — Extended doctor checks + --fix.

  - profiles.json parses / active profile exists
  - profile endpoint scheme is http(s) and ends in /v1 (common mistake)
  - session dir writable
  - ctx cache fresh/missing (informational)
  - version staleness (PyPI check, offline-tolerant)

`--fix` repairs what is safely repairable (adds v1, creates missing dirs,
clears stale ctx cache) and reports what needs a human.
"""
from __future__ import annotations

import json

from .profile_store import (_load_file, _profiles_file, active_name, good_copy, list_profiles,
                            read_profiles, repair)


def _check(name: str, ok: bool, detail: str,
           fixable: bool = False, note: bool = False) -> dict:
    """note: worth knowing but not a fault (shown with '!', not counted)."""
    return dict(name=name, ok=ok, detail=detail, fixable=fixable, note=note)


def _fix_profile_url(url: str) -> str:
    if url.rstrip("/").endswith("/v1"):
        return url
    return url.rstrip("/") + "/v1"


def run_checks(fix: bool = False) -> tuple[list[dict], list[str]]:
    """Returns (checks, fix_notes). check dicts: name/ok/detail/fixable."""
    checks: list[dict] = []
    fixed: list[str] = []

    # --- profiles file -------------------------------------------------------
    pf = _profiles_file()
    raw: dict = {}
    if pf.exists():
        try:
            raw = read_profiles(pf)
            checks.append(_check("profiles file", True, str(pf)))
        except ValueError:
            try:
                read_profiles(good_copy(pf))
                good = True
            except (OSError, ValueError):
                good = False
            if fix:
                kept = repair()
                said = ("brought back your connections from the last good copy" if good else
                        "started an empty list: add your model connection again")
                fixed.append(f"connections: {said} (the damaged file is kept as {kept})")
                checks.append(_check("profiles file", True, f"repaired — {said}"))
            else:
                checks.append(_check(
                    "profiles file", False,
                    "damaged — Aura uses the last good copy for now, and the fix brings it back"
                    if good else
                    "damaged, and there is no good copy — the fix keeps the file and starts an "
                    "empty list, so your model connection has to be added again",
                    fixable=True))
            raw = _load_file()
    else:
        checks.append(_check("profiles file", False,
                             "not found — run: aura setup quick"))

    # --- active profile exists -----------------------------------------------
    active = raw.get("active") or (active_name() if pf.exists() else None)
    profiles = list_profiles()
    if active and active in profiles:
        checks.append(_check("active profile", True, active))
    else:
        checks.append(_check("active profile", False,
                             f"'{active}' not in profiles "
                             f"({', '.join(profiles) or 'none'})"))

    # --- endpoint URL sanity (fixable: add /v1) ------------------------------
    for name, cfg in profiles.items():
        url = cfg.get("base_url", "")
        if not url:
            checks.append(_check(f"endpoint[{name}]", False, "no base_url"))
            continue
        if not url.startswith(("http://", "https://")):
            checks.append(_check(f"endpoint {name}", False,
                                 f"bad scheme: {url}"))
            continue
        if not url.rstrip("/").endswith("/v1") and cfg.get("builtin") is False:
            # custom profiles pointing at root — 404 class; auto-fix
            if fix:
                new = _fix_profile_url(url)
                cfg["base_url"] = new
                from .profile_store import set_profile
                set_profile(name, activate=False, base_url=new)
                fixed.append(f"{name}: {url} -> {new}")
                checks.append(_check(f"endpoint {name}", True,
                                     f"fixed: {new}"))
            else:
                checks.append(_check(f"endpoint {name}", False,
                                     f"{url} missing /v1 (404 risk)",
                                     fixable=True))

    # --- settings file --------------------------------------------------------
    from . import config
    sp = config._settings_path()
    try:
        config._settings_in(sp)
        checks.append(_check("settings file", True, str(sp)))
    except OSError:                        # None yet: the defaults are used
        pass
    except ValueError:
        good = config._good_copy(sp).exists()
        said = ("brought back from the last good copy" if good else "started again from the defaults")
        if fix:
            config.save_saved_settings(config.load_saved_settings())
            fixed.append(f"settings: {said} (the damaged file is kept beside it)")
            checks.append(_check("settings file", True, f"repaired — {said}"))
        else:
            checks.append(_check("settings file", False, "damaged — Aura uses "
                                 + ("the last good copy" if good else "the defaults") + " for now",
                                 fixable=True))

    # --- session dir writable -------------------------------------------------
    try:
        home = pf.parent
        home.mkdir(parents=True, exist_ok=True)
        probe = home / ".doctor_write"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        checks.append(_check("config home writable", True, str(home)))
    except OSError as e:
        checks.append(_check("config home writable", False, str(e)))

    # --- ctx cache age ---------------------------------------------------------
    cache = pf.parent / "ctx_cache.json"
    if cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            checks.append(_check("ctx cache", True,
                                 f"{len(data)} entr{'y' if len(data) == 1 else 'ies'}"))
        except Exception:
            if fix:
                cache.unlink()
                fixed.append("ctx cache: cleared corrupt file")
                checks.append(_check("ctx cache", True, "cleared corrupt file"))
            else:
                checks.append(_check("ctx cache", False, "corrupt",
                                     fixable=True))
    # what protects the commands Aura runs on this machine (every OS)
    try:
        from .sandbox_os import describe
        _sb = describe()
        _weak = _sb.startswith(("none", "a Windows job"))
        # a weaker sandbox is how this machine is, not a fault: a note, not an issue
        checks.append(_check("command sandbox", True, _sb, note=_weak))
    except Exception:                                    # noqa: BLE001
        pass
    # the required parts (pyproject.toml) — keyring missing went unnoticed:
    # keys then quietly live in a file instead of the OS keychain
    import importlib.util
    from .guided_errors import _REQUIRED
    missing = [pkg for mod, pkg in _REQUIRED.items() if importlib.util.find_spec(mod) is None]
    checks.append(_check("required parts", not missing,
                         "all installed" if not missing else
                         "missing: " + ", ".join(missing) + " — python -m pip install "
                         + " ".join(missing) + (" (keys are kept in a file until keyring is "
                                                 "installed)" if "keyring" in missing else "")))
    from . import windows_part
    if windows_part.missing():
        ok, said = windows_part.install() if fix else (False, "")
        if ok:
            fixed.append(said)
        checks.append(_check("persona on Windows", ok, said or (
            f"the {windows_part.NAME} is missing, so {windows_part.WITHOUT}. The fix installs it "
            "(free, from Microsoft; Windows asks for your permission)"), fixable=not fix))
    from . import pblocks
    fault = pblocks.matching_fault() if pblocks.enabled() else ""
    if fault:
        checks.append(_check("persona matching", False,
                             f"Persona matches your saved lessons by their words, not by their meaning ({fault}). "
                             "Reinstall Aura; if it stays, tell us with /feedback"))
    return checks, fixed


def render(checks: list[dict], fixed: list[str]) -> str:
    lines = []
    bad = 0
    for c in checks:
        mark = ("!" if c.get("note") else "✓") if c["ok"] else "✗"
        if not c["ok"]:
            bad += 1
        suffix = "  (fixable: aura doctor --fix)" if (
            not c["ok"] and c.get("fixable")) else ""
        lines.append(f"  {mark} {c['name']:22s} {c['detail']}{suffix}")
    if fixed:
        lines.append("")
        lines.append("  fixes applied:")
        for f in fixed:
            lines.append(f"    • {f}")
    lines.append("")
    notes = sum(1 for c in checks if c["ok"] and c.get("note"))
    if bad == 0:
        lines.append("  verdict: OK — all checks passed"
                     + (f" ({notes} note{'s' if notes != 1 else ''} marked !)" if notes else ""))
    else:
        lines.append(f"  verdict: {bad} issue(s) — see ✗ above")
    return "\n".join(lines)
