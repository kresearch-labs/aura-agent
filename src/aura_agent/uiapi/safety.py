"""Safety, Insights, Models, Options, First-start routes (, B.20–B.23, B.1)."""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from .errors import Refused
from ..guided_errors import _TONE_FIXES, _card_fix, _plain_why, explain_error


def _json(h, code: int, payload: dict) -> None:
    h.answer(code, json.dumps(payload, default=str).encode("utf-8"),
             "application/json; charset=utf-8")


def _eng(app) -> Path:
    return Path(app.runtimes.eng)


def _workspace(app):
    """The project folder (the same resolution routes._app_note uses)."""
    ws = getattr(app, "workspace", None)
    if ws is not None:
        return ws
    from .. import paths
    return paths.workspace_for(_eng(app))


# --- 9.3.2 remainder — the cost + needs lines under each option row ---------

def _cost_needs(o) -> tuple[str, str]:
    """Cost line (registry's cost()) and needs line (registry's needs()), both
    best-effort: a row never fails the page."""
    cost = needs = ""
    try:
        c = o.cost() if o.cost else None
        cost = f"~{int(c)} tokens/call when sent" if c else ""
    except Exception:                         # noqa: BLE001 - line is cosmetic
        cost = ""
    try:
        needs = str(o.needs()) if o.needs else ""
    except Exception:                         # noqa: BLE001
        needs = ""
    return cost, needs


# --- Options (generated from the registry, B.23.3) --------------------------

def _status_line_state() -> dict:
    """."""
    from types import SimpleNamespace
    from ..tui.app import ChatApp
    return {
        "available": list(ChatApp.STATUS_PARTS),
        "active": ChatApp._status_parts(SimpleNamespace(
            _status_cfg=None, STATUS_PARTS=ChatApp.STATUS_PARTS)),
    }


def _status_line_set(raw) -> dict:
    """Persist the same ui_statusline profile value as /statusline."""
    from .. import config
    from ..options import log_saved
    from ..tui.app import ChatApp
    values = raw if isinstance(raw, (list, tuple)) else str(raw or "").split(",")
    chosen = [str(value).strip().lower() for value in values if str(value).strip()]
    unknown = [value for value in chosen if value not in ChatApp.STATUS_PARTS]
    if unknown:
        raise ValueError("unknown status line item(s): " + ", ".join(unknown))
    saved = config.load_saved_settings()
    log_saved("look.statusline", {"ui_statusline": saved.get("ui_statusline")})
    saved["ui_statusline"] = chosen
    config.save_saved_settings(saved)
    return {"ok": True, **_status_line_state()}


def options_list(h, app, query) -> None:  # GET options
    from .. import options as O
    from .. import features as F
    rows = []
    for o in O._options():
        try:
            val = O.get(o.key)
        except Exception:                     # noqa: BLE001
            val = o.default
        cost, needs = _cost_needs(o)
        rows.append({
            "key": o.key, "section": o.section, "label": o.label,
            "about": o.about, "kind": o.kind,
            "choices": list(o.choices), "lo": o.lo, "hi": o.hi,
            "value": O.fmt(val), "changed": O.changed(o),
            "user_only": bool(o.user_only),
            "cost": cost, "needs": needs,
        })
    _json(h, 200, {"options": rows,
                   "features": [{"name": name, "meaning": F.FEATURES[name][1],
                                 "on": name in F.active(),
                                 "user_only": name in F.USER_ONLY}
                                for name in F.FEATURES],
                   "feature_presets": [{"name": name,
                                        "features": sorted(values),
                                        "active": F.active() == set(values)}
                                       for name, values in F.PRESETS.items()],
                   "status_line": _status_line_state()})


def options_set(h, app, body) -> None:  # POST options {key, value}
    from .. import options as O
    key = str(body.get("key", ""))
    raw = body.get("value")
    if key == "look.statusline":
        try:
            result = _status_line_set(raw)
        except ValueError as e:
            _json(h, 400, {"ok": False, "error": str(e)})
            return
        _json(h, 200, result)
        return
    if key == "features.preset" or key.startswith("features."):
        from .. import features as F
        word = str(raw or "").strip().lower()
        if key == "features.preset":
            preset = word
            if preset not in F.PRESETS:
                _json(h, 400, {"ok": False, "error": "unknown feature preset"})
                return
            note = F.apply_preset(preset, permanent=True)
            _json(h, 200, {"ok": True, "message": note,
                           "active": sorted(F.active())})
            return
        name = key.split(".", 1)[1]
        if name not in F.FEATURES or word not in ("on", "off", "true", "false", "1", "0"):
            _json(h, 400, {"ok": False, "error": "feature value is on or off"})
            return
        note = F.set_feature(name, word in ("on", "true", "1"), permanent=True)
        _json(h, 200, {"ok": True, "name": name, "value": word,
                       "message": note, "active": sorted(F.active())})
        return
    try:
        o = O.by_key(key)
    except KeyError as e:
        _json(h, 404, {"ok": False, "error": str(e)})
        return
    if o.user_only and body.get("who") == "model":
        _json(h, 400, {"ok": False, "error": "that option is user-only — the model's settings_set refuses it"})
        return
    try:
        old, new = O.set_(key, raw, who=str(body.get("who", "user")))
    except Exception as e:                    # noqa: BLE001 - bad value shape
        _json(h, 400, {"ok": False, "error": f"rejected: {e}"})
        return
    _json(h, 200, {"ok": True, "old": O.fmt(old), "value": O.fmt(new)})


def options_find(h, app, query) -> None:  # GET options/find?q=&limit=
    """Rank the registry against the user's words (options.find, bm25).

    Same row shape as options_list minus the knobs — a finder, not an editor."""
    from .. import options as O
    q = str(query.get("q", ""))
    try:
        limit = max(1, min(50, int(query.get("limit", 8))))
    except (TypeError, ValueError):
        limit = 8
    hits = []
    if q.strip():
        try:
            hits = O.find(q, limit=limit)
        except Exception:                     # noqa: BLE001 - the finder must not 500
            hits = []
    rows = []
    for o in hits:
        try:
            val = O.get(o.key)
        except Exception:                     # noqa: BLE001
            val = o.default
        cost, needs = _cost_needs(o)
        rows.append({
            "key": o.key, "section": o.section, "label": o.label,
            "about": o.about, "kind": o.kind,
            "value": O.fmt(val), "changed": O.changed(o),
            "user_only": bool(o.user_only),
            "cost": cost, "needs": needs,
        })
    _json(h, 200, {"q": q, "options": rows})


def options_undo(h, app, body) -> None:  # POST options/undo
    """Revert the most recent change (the undo log's last line)."""
    from .. import options as O
    try:
        msg = O.undo()
    except Exception as e:                    # noqa: BLE001 - nothing sane to undo
        _json(h, 400, {"ok": False, "error": str(e)[:120]})
        return
    _json(h, 200, {"ok": not msg.startswith("nothing"), "message": msg})


# --- Safety (B.22): keys, sandbox, grades, vault state, doctor ---------------

def _assist_state() -> dict:
    """How much Aura asks in new chats, with every choice in plain words."""
    from .. import options as O
    from ..autonomy import ASK_LEVELS
    levels = [{"id": k, "name": name, "about": about}
              for k, (name, about) in ASK_LEVELS.items()]
    try:
        return {"level": O.get("assist.level"), "levels": levels}
    except Exception:                         # noqa: BLE001 - registry unavailable
        return {"level": "", "levels": levels}


def _safe_box() -> dict:
    """Does a safe box hold commands here, and can Aura get one? Plain words."""
    from .. import sandbox_os
    detail = sandbox_os.describe()
    works = not detail.startswith(("a Windows job object only", "none on"))
    box = {"works": works, "can_get": False, "note": ""}
    if works or not sys.platform.startswith("win"):
        return box
    from .. import sandbox_win as SW
    if SW.offered() and SW.installed() is None:
        box.update(can_get=True, size_mb=round(SW.PACKAGE_SIZE / 1e6))
    elif SW.installed():
        box["note"] = ("Microsoft's safe box is saved, but this Windows can't run it yet: it "
                       "needs Windows 11 24H2 with the August 2026 update.")
    else:
        box["note"] = "Docker Desktop or WSL2 can give commands a safe box on this computer."
    return box


def _storage_state() -> dict:
    """Measured native storage ledger; no deletion or fabricated lock control."""
    from .. import options as O
    from .. import storage
    try:
        return {"corners": storage.corners(),
                "largest_chats": [{"file": name, "bytes": size}
                                  for name, size in storage.biggest_chats()],
                "sweepable_bytes": storage.sweepable_bytes(),
                "sweep_days": int(O.get("storage.sweep_days") or 0),
                "lock_implementation": None}
    except Exception as exc:                         # noqa: BLE001 - honest unavailable ledger
        return {"corners": {}, "largest_chats": [], "sweepable_bytes": None,
                "sweep_days": None, "lock_implementation": None,
                "error": str(exc)[:120]}


def _outside_rows(app) -> list[str]:
    """The shared project's saved folders, in their native resolved form."""
    from .. import outside
    return sorted(str(path.resolve()) for path in outside.saved(_eng(app)))


def _sync_outside_folder(app, folder: Path, allow: bool) -> None:
    """Apply a saved-project mutation to the already-open mediators too."""
    for runtime in (getattr(app.runtimes, "by_id", {}) or {}).values():
        mediator = getattr(runtime, "m", None)
        granted = getattr(mediator, "outside_ok", None)
        if granted is None:
            continue
        (granted.add if allow else granted.discard)(folder)
        mediator.remember_chat_state(
            {"dirs_ok": sorted(str(path) for path in granted)})


def _audit_verification(eng: Path) -> dict:
    """Read the native audit-chain verdict with an honest transport fallback."""
    from .. import audit_chain
    try:
        return audit_chain.verify_chain(eng)
    except Exception:                          # noqa: BLE001 - no fabricated green state
        return {"ok": False, "available": False, "checked": 0,
                "total": 0, "legacy": 0, "breaks": [],
                "note": "audit integrity unavailable: the native chain could not be read"}


def _receipt_verification(eng: Path) -> dict:
    """Delegate receipt integrity to receipts.verify_chain unchanged."""
    from ..receipts import verify_chain
    try:
        return verify_chain(eng)
    except Exception:                          # noqa: BLE001 - storage/backend unavailable
        return {"ok": False, "checked": 0, "breaks": [],
                "no_self_check": 0, "available": False,
                "note": "receipt integrity unavailable: the native chain could not be read"}


def _safety_core(app, audit_rows: list[dict]) -> dict:
    """Project the live mediator's own tiers/budgets and its native refusals."""
    from ..mediator import BlastRadius

    budgets = []
    for chat_id, runtime in (getattr(app.runtimes, "by_id", {}) or {}).items():
        mediator = getattr(runtime, "m", None)
        limits = getattr(mediator, "budgets", None)
        if mediator is None or limits is None:
            continue
        budgets.append({
            "chat_id": chat_id,
            "mode": getattr(mediator, "mode", "not recorded"),
            "assist": getattr(mediator, "assist", "not recorded"),
            "per_call_timeout": getattr(limits, "per_call_timeout", None),
            "token_ceiling": getattr(limits, "token_ceiling", None),
            "tokens_spent": getattr(limits, "tokens_spent", None),
            "tool_caps": dict(getattr(limits, "session_tool_caps", {}) or {}),
            "tool_counts": dict(getattr(limits, "_tool_counts", {}) or {}),
        })
    cutoff = time.time() - 7 * 86400
    refusals = []
    for row in audit_rows:
        try:
            recent = float(row.get("ts") or 0) >= cutoff
        except (TypeError, ValueError):
            recent = False
        if recent and str(row.get("status") or "").startswith("REFUSED"):
            refusals.append({"ts": row.get("ts"), "call": row.get("call", ""),
                             "target": row.get("target"),
                             "status": str(row.get("status") or "")})
    refusals.sort(key=lambda row: float(row.get("ts") or 0), reverse=True)
    tier_about = {
        "read": "cannot change the target or project state",
        "write": "can change files inside the allowed project scope",
        "execute": "can run commands or reach the scoped network",
    }
    return {
        "one_door": "every tool call passes through Mediator.execute: the model proposes; Safety core decides",
        "tiers": [{"name": tier.value, "about": tier_about[tier.value]}
                  for tier in BlastRadius],
        "budgets": budgets,
        "budget_note": "live mediator ceilings and counters; no active chat Safety core is open"
                       if not budgets else "live mediator ceilings and counters",
        "refusals_this_week": len(refusals),
        "refusals": refusals[:50],
    }


def _key_label(name: str) -> str:
    from ..keystore import _label
    return name[4:] if name.startswith("cmd:") else _label(name)


_LOCKED = "your keys are locked — enter the password first"


def safety_overview(h, app, query) -> None:  # GET safety
    from ..keystore import keychain_available, names, backend, describe, locked
    from .. import site_vault, sandbox_os, audit_chain
    eng = _eng(app)
    # names only — the values never ride a reply (9.6's rule)
    where = backend()
    from ..uiserver.attach import is_internal
    # a site login has its own list below, so it isn't shown twice
    keys = [{"name": n, "label": _key_label(n), "where": where, "value": "stored"}
            for n in names() if not is_internal(n) and not n.startswith("login:")]
    chain, rows = [], []
    try:
        rows = audit_chain._load(eng)
        chain = audit_chain.chain_summary(rows)
    except Exception:                          # noqa: BLE001 - no chain yet is fine
        pass
    audit_verification = _audit_verification(eng)
    receipt_verification = _receipt_verification(eng)
    audit_intact = (None if not audit_verification.get("available")
                    or (audit_verification["ok"] and audit_verification.get("legacy"))
                    else audit_verification["ok"])
    receipts_intact = (receipt_verification["ok"]
                       if receipt_verification.get("checked", 0)
                       or receipt_verification.get("breaks") else None)
    sandbox = sandbox_os.describe()            # The same answer the doctor gives
    # the project's allowed-websites scope (names only, as everywhere)
    allowed = {}
    try:
        from ..engagement import load_scope
        sc = load_scope(_eng(app)) or {}
        allowed = {"domains": list(sc.get("domains") or []),
                   "hosts": list(sc.get("hosts") or []),
                   "cidrs": list(sc.get("cidrs") or []),
                   "web_all": bool(sc.get("web_all", True))}     # As Scope reads it
    except Exception:                          # noqa: BLE001 - no scope yet is fine
        pass
    _json(h, 200, {
        "keys": keys,
        "keychain": keychain_available(),
        "keystore_where": describe(),
        "grades": ["G0", "G1", "G2", "G3"],
        "assist": _assist_state(),
        "allowed": allowed,
        "outside": _outside_rows(app),
        "audit": chain[-12:], "audit_intact": audit_intact,
        "audit_verification": audit_verification,
        "receipts_intact": receipts_intact,
        "receipt_verification": receipt_verification,
        "audit_view": audit_chain.chain_view(eng),
        "history": audit_chain.history(rows),
        "safety_core": _safety_core(app, rows),
        "sites": site_vault.labels(),          # Site + user NAMES only
        "sandbox": sandbox,
        "safe_box": _safe_box(),
        "keys_locked": locked(),
        "storage": _storage_state(),
        "keystore_backend": where,
        "doctor": _doctor_rows(),
    })


def _rows_of(eng) -> list[dict]:
    from .. import audit_chain
    try:
        return audit_chain._load(eng)
    except Exception:                          # noqa: BLE001 - the verdict says why
        return []


def safety_audit_verify(h, app, body) -> None:  # POST safety/audit/verify
    """Verify both existing ledgers from the Safety page; never mutate either."""
    from .. import audit_chain
    eng = _eng(app)
    audit = _audit_verification(eng)
    receipts = _receipt_verification(eng)
    try:
        view = audit_chain.chain_view(eng)
    except Exception:                          # noqa: BLE001 - verdict already says why
        view = "audit timeline unavailable — the native chain could not be read"
    _json(h, 200, {"ok": bool(audit["ok"] and receipts["ok"]),
                   "audit": audit, "receipts": receipts,
                   "audit_view": view, "history": audit_chain.history(_rows_of(eng))})


# What each check is called here, and the page that puts it right.
_CHECKS = {
    "profiles file": ("Your model connections", ""),
    "active profile": ("The connection in use", "models"),
    "settings file": ("Your settings", ""),
    "config home writable": ("Aura's own folder", ""),
    "ctx cache": ("Saved model sizes", ""),
    "command sandbox": ("Safe box for commands", "safety"),
    "required parts": ("Parts Aura needs", ""),
    "persona on Windows": ("A Windows part Persona needs", ""),
    "persona matching": ("How Persona finds lessons", ""),
}


def _doctor_rows(checks=None) -> list[dict]:
    """The terminal's checks in plain words: label, say (one sentence), to (the page)."""
    if checks is None:
        from ..doctor_checks import run_checks
        try:
            checks, _fixed = run_checks()
        except Exception:                      # noqa: BLE001 - the page still opens
            return []
    rows = []
    for c in checks:
        name, ok, detail = c.get("name", ""), bool(c.get("ok")), str(c.get("detail") or "")
        label, to = _CHECKS.get(name, (name, ""))
        say = detail[:1].upper() + detail[1:]
        if name.startswith("endpoint"):
            label, to = f"Address of {name[8:].strip(' []')}", "models"
            if c.get("fixable"):
                say = "The address doesn't end with /v1, so the model can't be found. Aura can add it."
            elif not ok:
                say = "This connection has no usable address."
        elif name == "active profile" and not ok:
            say = "No model is connected yet."
        elif name == "profiles file" and not ok and not c.get("fixable"):
            say, to = "No model is connected yet.", "models"
        elif name == "ctx cache" and not ok:
            say = "This file is damaged. Aura can clear it and fill it again."
        elif name == "required parts" and not ok:
            say = detail.split(" — ")[0][:1].upper() + detail.split(" — ")[0][1:] + ". Installing Aura again adds them."
        elif name == "command sandbox" and c.get("note"):
            say = ("Commands Aura runs can reach your files and the internet. "
                   "A safe box puts a wall around them.")
        elif ok and name in ("profiles file", "settings file", "config home writable"):
            say = ""                           # A folder path says nothing here
        rows.append({"name": name, "ok": ok, "note": bool(c.get("note")), "detail": detail,
                     "label": label, "say": say, "to": "" if ok and not c.get("note") else to,
                     "fixable": bool(c.get("fixable")) and not ok})
    return rows


def _model_row() -> dict:
    """Does the model in use answer? The terminal's doctor asks the same way."""
    from ..config import resolve
    from ..llm import LLMClient
    row = {"name": "model server", "label": "Your model", "ok": False, "note": False,
           "detail": "", "fixable": False, "to": "models"}
    try:
        profile = resolve(None)
        got = LLMClient(profile).ping()
    except Exception as e:                     # noqa: BLE001 - said on the row
        return dict(row, detail=type(e).__name__, say="No model is connected yet.")
    said = str(got.get("error") or "")
    if got.get("ok"):
        return dict(row, ok=True, to="", say=f"{profile.name} answers.")
    if "401" in said or "403" in said:
        say = f"{profile.name} answers, but it refused the key."
    elif "HTTP Error" in said:                 # It is there; it just has no list of models
        return dict(row, ok=True, to="", say=f"{profile.name} answers.")
    else:
        say = f"{profile.name} doesn't answer. Check that it is running and that the address is right."
    return dict(row, detail=said[:200], say=say)


def safety_doctor(h, app, query) -> None:  # GET safety/doctor — every check, and the model
    _json(h, 200, {"doctor": [_model_row(), *_doctor_rows()], "checked": time.time()})


def problem_report(h, app, query) -> None:  # GET safety/report — shown first, saved by the page
    from ..feedback import form_url, system_name
    from ..problem_report import build
    from .. import __version__
    url, _cut = form_url("", __version__, system_name(), "")
    _json(h, 200, {"text": build(_eng(app)), "form": url,
                   "name": f"aura-problem-report-{time.strftime('%Y%m%d-%H%M')}.md"})


def _keys_now(app) -> None:
    """Open chats that started while the keys were locked get their model key."""
    from .. import profile_store
    for rt in list((getattr(app.runtimes, "by_id", None) or {}).values()):
        p = getattr(getattr(rt.loop, "llm", None), "p", None)
        if p is not None and not getattr(p, "api_key", None):
            key = (profile_store.get_profile(getattr(p, "name", "")) or {}).get("api_key")
            if key:
                p.api_key = key


def keystore_change(h, app, body) -> None:  # POST safety/keystore {op, password}
    """The CLI lock/unlock operation without an interactive password prompt."""
    import os
    from .. import keystore as K

    op = str(body.get("op") or "")
    password = str(body.get("password") or "")
    before = K.backend()
    if op == "open":                           # For this run only; the vault stays
        try:
            opened = before != "vault" or K.open_vault(password)
        except Exception:                      # noqa: BLE001 - a damaged file, a missing package
            _json(h, 500, {"ok": False, "error": "the locked keys could not be read"})
            return
        if not opened:
            _json(h, 422, {"ok": False, "error": "that isn't the password"})
            return
        _keys_now(app)
        _json(h, 200, {"ok": True, "locked": False, "backend": before,
                       "backend_label": K.describe(before), "moved": 0})
        return
    if op == "lock" and len(password) < 8:
        _json(h, 422, {"ok": False,
                       "error": "use at least 8 characters for the vault password"})
        return
    if op == "lock" and before == "vault":
        _json(h, 200, {"ok": True, "locked": True, "backend": before,
                       "backend_label": K.describe(before), "moved": 0})
        return
    if op == "unlock" and before != "vault":
        _json(h, 200, {"ok": True, "locked": False, "backend": before,
                       "backend_label": K.describe(before), "moved": 0})
        return
    forced = (os.environ.get("AURA_KEYSTORE") or "").lower()
    if forced in K.BACKENDS:
        _json(h, 409, {"ok": False,
                       "error": f"AURA_KEYSTORE={forced} fixes the backend; unset it before changing backends"})
        return
    target = "vault" if op == "lock" else (
        "keyring" if K.keychain_available() else "file")
    had_password = "AURA_VAULT_PASSWORD" in os.environ
    previous = os.environ.get("AURA_VAULT_PASSWORD")
    try:
        if op == "unlock":
            os.environ["AURA_VAULT_PASSWORD"] = password
        moved = K.move_all(target, password if op == "lock" else None)
    except K.KeyStoreError:
        _json(h, 422, {"ok": False,
                       "error": "the vault could not be opened with that password"})
        return
    except Exception:                          # noqa: BLE001 - storage errors can contain values
        _json(h, 500, {"ok": False,
                       "error": "the key store backend could not be changed"})
        return
    finally:
        if had_password:
            os.environ["AURA_VAULT_PASSWORD"] = previous or ""
        else:
            os.environ.pop("AURA_VAULT_PASSWORD", None)
    _json(h, 200, {"ok": True, "locked": target == "vault", "backend": target,
                   "backend_label": K.describe(target), "moved": moved})


def site_logins_add(h, app, body) -> None:  # POST safety/site-logins/add
    """Save only through site_vault, which stores inside the native keystore."""
    from .. import site_vault
    site = str(body.get("site") or "")
    user = str(body.get("user") or "")
    from ..keystore import locked
    if locked():
        _json(h, 409, {"ok": False, "error": _LOCKED})
        return
    try:
        saved = site_vault.add(site, user, str(body.get("password") or ""),
                               str(body.get("totp") or "") or None)
    except (ValueError, TypeError) as e:
        # binascii.Error (a ValueError) is the code secret; the others name the site
        why = str(e) if "website address" in str(e) else (
            "the one-time-code secret isn't valid — copy it again, or leave it empty")
        _json(h, 422, {"ok": False, "error": why})
        return
    except Exception:                          # noqa: BLE001 - store errors may contain values
        _json(h, 500, {"ok": False, "error": "the site login could not be stored"})
        return
    if not saved:
        _json(h, 500, {"ok": False, "error": "the site login could not be stored"})
        return
    _json(h, 200, {"ok": True, "site": site_vault.normal_site(site),
                   "user": user, "note": "saved in the native key store"})


def site_logins_remove(h, app, body) -> None:  # POST safety/site-logins/remove
    from .. import site_vault
    site = str(body.get("site") or "")
    user = str(body["user"]) if body.get("user") is not None else None
    try:
        removed = site_vault.remove(site, user)
    except Exception:                          # noqa: BLE001 - no store detail crosses
        _json(h, 500, {"ok": False, "error": "the site login could not be removed"})
        return
    _json(h, 200, {"ok": removed > 0, "removed": removed,
                   "site": site_vault.normal_site(site), "user": user})


def safety_auth(h, app, query) -> None:  # GET safety/auth
    """."""
    from .. import auth
    try:
        info = auth.collect()
    except Exception:                          # noqa: BLE001 - never echo store errors
        _json(h, 500, {"ok": False,
                       "error": "the credential inventory could not be read"})
        return
    _json(h, 200, {"ok": True, "auth": info})


def safety_key(h, app, body) -> None:  # POST safety/key {name, value?, op}
    from .. import keystore as K
    op = str(body.get("op", "set"))
    name = str(body.get("name", ""))
    if not name:
        _json(h, 400, {"ok": False, "error": "no key name"})
        return
    if op == "delete":
        if K.locked():
            _json(h, 409, {"ok": False, "error": _LOCKED})
            return
        try:
            K.remove(name)   # Keystore's real API (delete/rename-wise: remove)
        except Exception:                      # noqa: BLE001 - store errors may contain values
            _json(h, 500, {"ok": False, "error": "the key could not be removed"})
            return
        _json(h, 200, {"ok": True})
        return
    value = body.get("value")
    name = name.strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", name):
        _json(h, 422, {"ok": False, "error": "a key name is letters, numbers, _ and - — "
                                             "like BRAVE_API_KEY"})
        return
    if not value:
        _json(h, 422, {"ok": False, "error": "type or paste the key first"})
        return
    if K.locked():
        _json(h, 409, {"ok": False, "error": _LOCKED})
        return
    # where Aura and its commands look for it (keybroker), as `aura keys set` does
    name = "cmd:" + name
    if name in K.names() and body.get("replace") is not True:
        _json(h, 409, {"ok": False, "exists": True,
                       "error": f"{name[4:]} is already saved"})
        return
    try:
        stored = K.put(name, str(value))
    except Exception:                          # noqa: BLE001 - never return the raw error
        _json(h, 500, {"ok": False, "error": "the key could not be stored"})
        return
    if not stored:
        _json(h, 500, {"ok": False, "error": "the key could not be stored"})
        return
    _json(h, 200, {"ok": True, "note": "stored — the reply never carries the value"})


# --- Safety depth (9.1.1–9.1.5): grants, sites, protected, secrets ----------

def grants_list(h, app, query) -> None:  # GET safety/grants
    from ..autonomy import list_grants
    try:
        rows = list_grants(_eng(app))
    except Exception:                          # noqa: BLE001 - a bad rules file
        rows = []
    _json(h, 200, {"grants": [{
        "id": g.get("id", ""), "grade": g.get("grade", ""),
        "tool": g.get("tool", ""), "target": g.get("target", ""),
        "scope": g.get("scope", ""), "label": g.get("label", ""),
        "expires": g.get("expires"), "words": _call_words(g),
    } for g in rows]})


def _call_words(row: dict) -> str:
    """"Edit README.md", "Run pytest -q" — not edit_file → README.md."""
    from ..tui.cells import tool_title
    tool, target = str(row.get("tool") or ""), str(row.get("target") or "")
    if tool in ("run_command", "process_start"):
        return f"Run {target}"
    verb, _ = tool_title(tool, {"path": target})
    return f"{verb} {target}"


def grants_allow(h, app, body) -> None:  # POST safety/grants/allow {grade, tool, target}
    """Save one suggestion, as /approvals allow <n> does; only a listed one."""
    from .. import approvals_suggest
    from ..autonomy import persist_grant
    eng = _eng(app)
    want = tuple(str(body.get(k) or "") for k in ("grade", "tool", "target"))
    if want not in [(s["grade"], s["tool"], s["target"])
                    for s in approvals_suggest.from_answers(eng)]:
        _json(h, 404, {"ok": False, "error": "that suggestion is no longer in the list"})
        return
    try:
        grant = persist_grant(eng, *want, label="saved from Settings")
    except (ValueError, OSError) as e:
        _json(h, 422, {"ok": False, "error": f"not saved: {e}"})
        return
    _json(h, 200, {"ok": True, "id": grant["id"]})


def grants_revoke(h, app, body) -> None:  # POST safety/grants/revoke {id}
    from ..autonomy import revoke_grant
    gid = str(body.get("id", ""))
    if not gid:
        _json(h, 400, {"ok": False, "error": "no grant id"})
        return
    try:
        gone = revoke_grant(_eng(app), gid)
    except Exception as e:                     # noqa: BLE001
        _json(h, 500, {"ok": False, "error": str(e)[:120]})
        return
    _json(h, 200, {"ok": bool(gone),
                   "note": f"revoked {gid}" if gone
                           else f"no saved permission with id {gid}"})


def suggestions_list(h, app, query) -> None:  # GET safety/suggestions
    """What you said yes to more than once; Save (grants_allow) keeps one."""
    from .. import approvals_suggest
    eng = _eng(app)
    rows, patterns = [], []
    try:
        rows = [dict(r, words=_call_words(r)) for r in approvals_suggest.from_answers(eng)]
    except Exception:                          # noqa: BLE001 - empty state is honest
        rows = []
    try:
        patterns = approvals_suggest.suggest(eng)
    except Exception:                          # noqa: BLE001
        patterns = []
    _json(h, 200, {"suggestions": rows, "patterns": patterns})


def _scope_now(app) -> None:
    """Open chats follow the new list at once, as after /scope in a terminal."""
    from ..engagement import load_scope
    from ..mediator import Scope
    for rt in list((getattr(app.runtimes, "by_id", None) or {}).values()):
        rt.loop.m.scope = Scope.from_dict(load_scope(_eng(app)))
        rt.loop.intent_scope = load_scope(_eng(app))


def sites_add(h, app, body) -> None:  # POST safety/sites/add {host}
    from .. import engagement
    host = str(body.get("host", "")).strip()
    if not host:
        _json(h, 400, {"ok": False, "error": "no host given"})
        return
    try:
        note = engagement.scope_add(_eng(app), host)
        _scope_now(app)
    except ValueError as e:                    # Not a website/IP/range shape
        _json(h, 400, {"ok": False, "error": str(e)})
        return
    except Exception as e:                     # noqa: BLE001 - unwritable scope.json
        _json(h, 500, {"ok": False, "error": str(e)[:120]})
        return
    _json(h, 200, {"ok": True, "note": note})


def sites_all(h, app, body) -> None:  # POST safety/sites/all {on} — web all on|off
    from .. import engagement
    try:
        note = engagement.set_web_all(_eng(app), body["on"])
        _scope_now(app)
    except OSError as e:
        _json(h, 500, {"ok": False, "error": str(e)[:120]})
        return
    _json(h, 200, {"ok": True, "note": note})


def safe_box_get(h, app, body) -> None:  # POST safety/safe-box {confirm}
    """Setup's own download of Microsoft's safe box, after a yes on the card."""
    if body.get("confirm") is not True:
        _json(h, 422, {"ok": False, "error": "say yes first"})
        return
    from .. import sandbox_win as SW
    if not _safe_box()["can_get"]:
        _json(h, 409, {"ok": False, "error": "there is nothing to get on this computer"})
        return
    try:
        SW.get(say=lambda _line: None)
    except RuntimeError as e:
        _json(h, 502, {"ok": False, "error": str(e)[:200]})
        return
    except OSError:
        _json(h, 502, {"ok": False, "error": "it couldn't be downloaded — nuget.org, Microsoft's "
                       "package site, may be down, or this computer is offline"})
        return
    try:
        from ..setup_steps import _SANDBOX
        _SANDBOX.clear()                       # The next check looks again
    except ImportError:
        pass
    _json(h, 200, {"ok": True, "safe_box": _safe_box()})


def sites_remove(h, app, body) -> None:  # POST safety/sites/remove {host}
    """Reached only after the page's yes-card: removal re-widens the project."""
    from .. import engagement
    host = str(body.get("host", "")).strip()
    if not host:
        _json(h, 400, {"ok": False, "error": "no host given"})
        return
    try:
        note = engagement.scope_remove(_eng(app), host)
        _scope_now(app)
    except Exception as e:                     # noqa: BLE001
        _json(h, 500, {"ok": False, "error": str(e)[:120]})
        return
    _json(h, 200, {"ok": not note.endswith("was not allowed"), "note": note})


def protected_list(h, app, query) -> None:  # GET safety/protected
    """protected.py's state, read-only: each name + WHY it is protected."""
    from .. import protected
    rows = [{"name": n, "kind": "file", "why": why}
            for n, why in protected._FILES.items()]
    rows += [{"name": n, "kind": "dir", "why": why}
             for n, why in protected._DIRS.items()]
    _json(h, 200, {"protected": rows})


def outside_check(h, app, body) -> None:  # POST safety/outside/check {path}
    """The folders-outside picker's honest stand-in: a typed path checked
    against outside.py — the refuse-reason (secret folder) or ok."""
    from .. import outside
    raw = str(body.get("path", "")).strip()
    if not raw:
        _json(h, 400, {"ok": False, "error": "no path given"})
        return
    try:
        reason = outside.never_reason(Path(raw).expanduser())
    except Exception as e:                     # noqa: BLE001 - unresolvable path
        _json(h, 400, {"ok": False, "error": str(e)[:120]})
        return
    _json(h, 200, {"ok": True, "allowed": reason is None,
                   "reason": reason or ""})


def outside_add(h, app, body) -> None:  # POST safety/outside/add {path}
    """Save one checked folder through outside.py and the live mediators."""
    from .. import outside
    raw = str(body.get("path", "")).strip()
    try:
        if raw:
            folder = Path(raw).expanduser().resolve()
        else:
            try:
                folder = outside.pick_folder(_workspace(app))
            except Exception:                     # noqa: BLE001 - no display/Tk
                _json(h, 409, {
                    "ok": False,
                    "error": "the native folder picker is not available on this system",
                    "outside": _outside_rows(app)})
                return
            if folder is None:
                _json(h, 200, {"ok": False, "cancelled": True,
                               "note": "no folder chosen",
                               "outside": _outside_rows(app)})
                return
        reason = outside.addable(folder)
    except (OSError, ValueError) as e:
        _json(h, 400, {"ok": False, "error": str(e)[:160]})
        return
    if reason:
        _json(h, 200, {"ok": False, "allowed": False,
                       "path": str(folder), "reason": reason})
        return
    try:
        outside.save(_eng(app), folder)
        _sync_outside_folder(app, folder, True)
    except OSError as e:
        _json(h, 500, {"ok": False, "error": str(e)[:160]})
        return
    _json(h, 200, {"ok": True, "allowed": True, "path": str(folder),
                   "note": "saved for this project", "outside": _outside_rows(app)})


def outside_remove(h, app, body) -> None:  # POST safety/outside/remove {path}
    """Remove a saved folder from outside.py and every open chat here."""
    from .. import outside
    raw = str(body.get("path", "")).strip()
    if not raw:
        _json(h, 400, {"ok": False, "error": "no path given"})
        return
    try:
        folder = Path(raw).expanduser().resolve()
        removed = outside.remove(_eng(app), folder)
        if removed:
            _sync_outside_folder(app, folder, False)
    except OSError as e:
        _json(h, 500, {"ok": False, "error": str(e)[:160]})
        return
    _json(h, 200, {"ok": removed, "path": str(folder),
                   "note": "removed from this project" if removed
                           else "no saved folder with that path",
                   "outside": _outside_rows(app)})


def secrets_state(h, app, query) -> None:  # GET safety/secrets
    from .. import secrets_guard
    try:
        state = secrets_guard.status()
    except Exception as e:                     # noqa: BLE001
        state = {"firewall": False,
                 "guards": [{"name": "state read failed", "armed": False,
                             "note": str(e)[:80]}]}
    _json(h, 200, {"secrets": state})


# --- Insights context ------------------------------------------------

def _native_session_usage(eng: Path) -> tuple[dict, dict[str, dict]]:
    """Project Session.native_usage without creating another token ledger."""
    from .. import session_store as SS
    from ..sessions import Session
    from ..usage_stats import new_native_usage

    total = new_native_usage()
    by_chat: dict[str, dict] = {}
    for row in SS.list_sessions(eng):
        try:
            usage = Session(eng / "sessions" / row["file"]).native_usage()
        except (OSError, ValueError, TypeError, KeyError):
            continue
        cid = str(row.get("id") or "")
        by_chat[cid] = usage
        for key in ("prompt", "completion", "total", "native_calls", "cache_reports"):
            total[key] = int(total.get(key) or 0) + int(usage.get(key) or 0)
        if usage.get("cache_reports"):
            total["cached"] = int(total.get("cached") or 0) + int(usage.get("cached") or 0)
    return total, by_chat


def _native_governor_history(eng: Path) -> tuple[list[dict], list[dict]]:
    """Read compaction and prune evidence from Session's own append-only record."""
    from .. import session_store as SS
    from ..sessions import Session

    compactions, prunes = [], []
    for row in SS.list_sessions(eng):
        try:
            session = Session(eng / "sessions" / row["file"], persist_view=False)
            state = session.state_at_seq(session.seq, preserve_history=True)
            chat_id = session.id
            for rec in state["compacts"]:
                compactions.append({
                    "kind": "compaction", "source": "native_session",
                    "chat_id": chat_id, "seq": rec.get("seq"),
                    "ts": rec.get("ts"), "kept": int(rec.get("kept") or 0),
                    "dropped": int(rec.get("dropped") or 0),
                    "summary_chars": len(str(rec.get("summary") or "")),
                })
            for message in state["messages"]:
                if message.get("role") != "tool":
                    continue
                text = str(message.get("content") or "")
                if not (text.startswith("[PRUNED ") or text.startswith("[TRIMMED]")):
                    continue
                size = re.search(
                    r"pruned\(([\d,]+) chars\)|· ([\d,]+) chars", text)
                chars = next((int(part.replace(",", ""))
                              for part in (size.groups() if size else ())
                              if part), None)
                prunes.append({
                    "kind": "prune", "source": "native_session",
                    "chat_id": chat_id, "seq": message.get("seq"),
                    "ts": message.get("ts"), "chars": chars,
                })
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return compactions, prunes


def _live_workset_prunes(runtime, chat_id: str) -> list[dict]:
    """Active WorkSet trim facts (step evidence, not invented timestamps)."""
    workset = getattr(getattr(runtime, "loop", None), "_workset", None)
    if workset is None:
        return []
    rows = []
    for _label, reason, _reopen, chars, step, _resource in (
            getattr(workset, "why", {}) or {}).values():
        rows.append({
            "kind": "prune", "source": "live_workset", "chat_id": chat_id,
            "ts": None, "step": step,
            "batch_count": int(getattr(workset, "batches", 0) or 0),
            "chars": int(chars), "reason": str(reason),
        })
    return rows


def _attach_governor_history(app, eng: Path, governor: dict, live: dict) -> None:
    compactions, prunes = _native_governor_history(eng)
    chat_id = live.get("chat_id")
    runtime = (getattr(app.runtimes, "by_id", {}) or {}).get(chat_id)
    if runtime is not None:
        prunes.extend(_live_workset_prunes(runtime, chat_id))
    rows = compactions + prunes
    rows.sort(key=lambda row: (row.get("ts") is None, -(row.get("ts") or 0)))
    governor["history"] = {"compactions": compactions, "prunes": prunes}
    governor["history_recorded"] = bool(rows)
    governor["rows"] = rows


def _live_context_projection(app) -> dict:
    """."""
    for chat_id, runtime in (getattr(app.runtimes, "by_id", {}) or {}).items():
        loop = getattr(runtime, "loop", None)
        governor = getattr(loop, "governor", None)
        if governor is None or not getattr(governor, "ctx", 0):
            continue
        from ..console import context_breakdown
        messages = list(getattr(getattr(runtime, "session", None), "messages", []) or [])
        sent = len(getattr(loop, "schemas", []) or [])
        try:
            from ..tool_schemas import SCHEMAS
            all_tools = len(SCHEMAS)
        except Exception:                       # noqa: BLE001 - native count unavailable
            all_tools = sent
        breakdown = context_breakdown(
            governor, messages, schema_tools_sent=sent, schema_tools_all=all_tools)
        categories = breakdown.pop("categories")
        return {"recorded": True, "chat_id": chat_id,
                **breakdown, "rows": categories}
    return {"recorded": False, "rows": [],
            "note": "nothing measured yet — open a chat"}


def _governor_projection(app) -> tuple[dict, dict]:
    """The selected live runtime's real governor/snapshot, or an honest empty state."""
    for chat_id, runtime in (getattr(app.runtimes, "by_id", {}) or {}).items():
        governor = getattr(getattr(runtime, "loop", None), "governor", None)
        if governor is None:
            continue
        snapshot = runtime.live_snapshot() if callable(getattr(runtime, "live_snapshot", None)) else {}
        return ({
            "recorded": True,
            "rows": [],
            "context": getattr(governor, "ctx", None),
            "threshold": getattr(governor, "threshold", None),
            "fire_pct": governor.fire_pct(),
            "token_ledger": getattr(governor, "token_ledger", 0),
            "measured": getattr(governor, "measured", 0),
            "note": "live governor threshold and native token ledger",
        }, {"chat_id": chat_id, **snapshot})
    return ({"recorded": False, "rows": [], "note": "nothing running right now"},
            {})


def insights_context(h, app, query) -> None:  # GET insights/context
    from .. import session_store as SS
    eng = _eng(app)
    native_total, native_by_chat = _native_session_usage(eng)
    grid = []
    try:
        for s in SS.list_sessions(eng):
            cid = s.get("id") or (s.get("meta") or {}).get("id", "")
            grid.append({"id": cid,
                         "title": s.get("title", ""),
                         "turns": int(s.get("messages") or s.get("count") or 0),
                         # the store's own context estimate for the chat
                         "ctx_used": int(s.get("tokens") or s.get("chars") or 0),
                         "native_usage": native_by_chat.get(cid, {}),
                         })
    except Exception:                          # noqa: BLE001 - no sessions yet
        grid = []
    cache = {"runs": 0, "calls": 0, "sent": 0, "kept": 0,
             "server_reports": 0, "server_cached": 0, "server_prompt": 0,
             "server_pct": None, "pct": 0, "guards": [],
             "breaks": {}, "divergence": [], "runs_detail": [],
             "provider_reported": False, "guard_provider_reported": False,
             "provider_cached_tokens": 0}
    try:
        for p in sorted((eng / "receipts").glob("*.json")):
            rec = json.loads(p.read_text(encoding="utf-8"))
            acc = rec.get("cache") if isinstance(rec, dict) else None
            if not isinstance(acc, dict):
                acc = (rec.get("data") or {}).get("cache") \
                    if isinstance(rec, dict) else None
            if isinstance(acc, dict):
                cache["runs"] += 1
                for k in ("calls", "sent", "kept", "server_reports",
                          "server_cached", "server_prompt"):
                    cache[k] += int(acc.get(k) or 0)
                detail = {k: int(acc.get(k) or 0) for k in
                          ("calls", "sent", "kept", "server_reports",
                           "server_cached", "server_prompt")}
                detail["receipt"] = p.name
                detail["breaks"] = acc.get("breaks") or {}
                cache["runs_detail"].append(detail)
                for reason, row in (acc.get("breaks") or {}).items():
                    merged = cache["breaks"].setdefault(
                        reason, {"n": 0, "resent": 0})
                    merged["n"] += int(row.get("n") or 0)
                    merged["resent"] += int(row.get("resent") or 0)
            if isinstance(rec, dict) and rec.get("guards") is not None:
                from ..receipts import guard_usage_audit
                audit = guard_usage_audit(rec)
                audit["receipt"] = p.name
                cache["guards"].append(audit)
                cache["guard_provider_reported"] = (
                    cache["guard_provider_reported"] or any(
                        int((g.get("native") or {}).get("cache_reports") or 0) > 0
                        for g in (rec.get("guards") or [])))
    except Exception:                          # noqa: BLE001 - a torn receipt
        pass
    if cache["sent"]:
        cache["pct"] = round(100 * cache["kept"] / cache["sent"])
    if cache["server_prompt"]:
        cache["server_pct"] = round(
            100 * cache["server_cached"] / cache["server_prompt"])
    cache["divergence"] = [
        {"reason": reason, "calls": row["n"], "resent_chars": row["resent"]}
        for reason, row in sorted(
            cache["breaks"].items(), key=lambda item: -item[1]["resent"])]
    cache["provider_cached_tokens"] = cache["server_cached"]
    stats = {}
    try:
        from ..insights import collect
        info = collect(eng)
        stats = dict(info)
    except Exception:                          # noqa: BLE001
        stats = {}
    # Current state and historical evidence are distinct native projections.
    governor, live = _governor_projection(app)
    _attach_governor_history(app, eng, governor, live)
    cache["provider_reported"] = bool(
        cache["server_reports"] or cache["guard_provider_reported"]
        or native_total["cache_reports"])
    cache["note"] = "shown only if the provider reports it."
    stats["native_usage"] = native_total
    _json(h, 200, {"grid": grid, "cache": cache, "stats": stats,
                   "native_usage": native_total, "context": _live_context_projection(app),
                   "governor": governor, "live": live})


def error_card(h, app, query) -> None:  # GET errors/card — 11.1
    class _FakeExc(Exception):
        pass
    kind = str(query.get("exc", "generic"))
    base = str(query.get("base", "")) or None
    exc = _FakeExc(kind)
    card = fix_card(exc, base)
    _json(h, 200, card)


# --- Insights (B.20) --------------------------------------------------------

def insights_overview(h, app, query) -> None:  # GET insights — by day/tool/task
    from ..insights import collect
    eng = _eng(app)
    info = collect(eng)
    _json(h, 200, {"insights": info})


def insights_usage(h, app, query) -> None:
    """GET /insights/usage?by=&since=&scope= — native receipt totals, never a
    second ledger. scope: project (the open one) or all, as `aura usage --all`."""
    from ..usage_report import project_dirs, usage_rows

    by = str(query.get("by") or "day")
    since = str(query.get("since") or "") or None
    if by not in ("day", "model", "task"):
        _json(h, 400, {"ok": False, "error": "usage can be grouped by day, model or task"})
        return
    try:
        rows = usage_rows(project_dirs(query.get("scope") == "all", _eng(app)), since=since, by=by)
    except ValueError:
        _json(h, 400, {"ok": False, "error": "the usage period is not valid"})
        return
    except OSError:
        _json(h, 503, {"ok": False, "error": "the native usage records could not be read"})
        return
    _json(h, 200, {"rows": rows})


# --- Models (B.21) -----------------------------------------------------------

def _model_fact_ability(rec: dict, name: str) -> bool | None:
    """Read one measured capability; unknown stays unknown, never coerced."""
    value = rec.get(name)
    cap = (rec.get("caps") or {}).get(name)
    if isinstance(cap, dict):
        value = cap.get("value")
    if isinstance(value, dict):
        value = value.get("value", value.get("choice"))
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return {"yes": True, "true": True, "no": False, "false": False}.get(
            value.lower())
    return None


def _model_tokens_today(eng: Path) -> dict[str, int]:
    """Thin adapter over the native receipt aggregation used by `aura usage`."""
    from ..usage_report import project_dirs, usage_rows
    try:
        rows = usage_rows(project_dirs(False, eng), since="today", by="model")
    except (OSError, ValueError, TypeError):
        return {}
    return {str(row["model"]): int(row["in"]) + int(row["out"])
            for row in rows}


def models_list(h, app, query) -> None:  # GET models — B.21 fields, 9.4.2 warnings
    from ..model_facts import load, price, model_key
    facts = load()
    models = []
    try:
        for name, f in (facts.get("models", {}) or {}).items():
            k = f.get("key") or name
            models.append({"name": name, "key": k,
                           "id": f.get("id") or name,
                           "model": f.get("model") or k.split("|", 1)[-1],
                           **{kk: f.get(kk) for kk in
                              ("provider", "context", "ctx_source", "tools",
                               "thinking", "vision", "edit_form")},
                           "price": price(k)})
    except Exception:                          # noqa: BLE001 - shape varies
        models = []
    # 9.4 — the CONFIGURED setups (profile store) are the models the user
    # really has; measured facts annotate them, absence shows as empty fields
    # (never a guess). Every row carries `id` — the use/test target.
    try:
        from ..profile_store import list_profiles
        from ..providers import provider_for_url
        have = {(m["name"], m["key"]) for m in models}
        for pname, cfg in list_profiles().items():
            base, mdl = cfg.get("base_url", ""), cfg.get("model", "")
            k = model_key(base, mdl)
            if (pname, k) in have:
                continue
            if not (pname.startswith("__") or mdl or base):
                continue
            models.append({
                "name": pname, "key": k, "id": pname, "model": mdl,
                "provider": cfg.get("provider") or provider_for_url(base) or (
                    "local" if "localhost" in base or "127.0.0.1" in base
                    else "openai-compatible"),
                "context": None, "ctx_source": None, "tools": None,
                "thinking": None, "vision": None, "edit_form": None,
                "price": price(k),
            })
    except Exception:                          # noqa: BLE001 - rows vary, page holds
        pass
    current = getattr(app.runtimes, "profile_name", None) if app.runtimes else None
    if not current:
        # No explicit --model launch override: read the same active setup as the CLI.
        from ..profile_store import active_name
        current = active_name()
    # Usage comes from native receipts, capabilities from model_facts, and
    # credential state from the shared profile/keystore inventory; missing
    # values stay null.
    from ..profile_store import list_profiles
    from ..keystore import describe
    from ..ctx_probe import ctx_from, describe_source
    from ..first_run import _is_local
    configured = list_profiles()
    daily_tokens = _model_tokens_today(_eng(app))
    # What a local server says about its models (no model call): asked together
    from ..connect import _facts_of
    from ..ctx_probe import server_models
    said = _facts_of([(c["base_url"], c.get("api_key")) for c in configured.values()
                      if c.get("model") and _is_local(c.get("base_url", ""))], server_models)
    live_profiles = [getattr(getattr(rt, "loop", None), "llm", None)
                     for rt in (getattr(app.runtimes, "by_id", {}) or {}).values()]
    live_profiles = [getattr(llm, "p", None) for llm in live_profiles if llm is not None]
    for row in models:
        rec = facts.get(row["key"], {}) if isinstance(facts, dict) else {}
        cfg = configured.get(row.get("id") or row.get("name"), {})
        base = cfg.get("base_url", "")
        local = row.get("provider") == "local" or bool(base and _is_local(base))
        says = said.get((base, cfg.get("api_key")), {}).get(row.get("model") or "", {})
        row["kind"] = "cloud" if says.get("cloud") else "local" if local else "api"
        if says.get("cloud") and (row.get("price") or {}).get("local"):
            row["price"] = None              # It runs in the maker's cloud: not known to be free
        row["default"] = (row.get("id") or row.get("name")) == current
        for ability in ("tools", "thinking", "vision"):
            row[ability] = _model_fact_ability(rec, ability)
            if row[ability] is None:
                row[ability] = says.get(ability)
        if row["tools"] is None and (rec.get("last_test") or {}).get("called_tool"):
            row["tools"] = True              # The Test button saw it use one
        row["edit_form"] = rec.get("edit_form")
        configured_context = cfg.get("context_length")
        server_context = ctx_from(
            (((rec.get("caps") or {}).get("server_info") or {}).get("value")))
        if configured_context:
            row["context"] = int(configured_context)
            row["ctx_source"] = describe_source("override")
        elif server_context:
            row["context"] = server_context
            row["ctx_source"] = describe_source("probed:server-info")
        elif says.get("context"):
            row["context"] = says["context"]
            row["ctx_source"] = "the most it can take"
        else:
            row["context"] = None
            row["ctx_source"] = None
        has_key = bool(cfg.get("api_key"))
        row["last_tested"] = rec.get("last_test") or rec.get("measured")
        row["tokens_today"] = daily_tokens.get(str(row.get("model") or ""))
        row["credential_location"] = describe() if has_key else (
            "no credential required for this local endpoint" if local else "no credential recorded")
        row["key_status"] = "stored" if has_key else ("not required" if local else "not recorded")
        row["this_chat"] = any(
            p is not None and (
                (row.get("id") or row.get("name")) == getattr(p, "name", "")
                or row.get("key") == model_key(
                    getattr(p, "base_url", ""), getattr(p, "model", "")))
            for p in live_profiles)
    _json(h, 200, {"models": models,
                   "current": current,
                   "setup_help": [{"name": name, "label": cfg.get("label", name),
                                   "key_page": cfg.get("key_page", ""),
                                   "base_url": cfg.get("base_url", ""),
                                   "note": cfg.get("note", ""),
                                   }
                                  for name, cfg in __import__(
                                      "aura_agent.providers", fromlist=["CLOUD_PROVIDERS"]
                                  ).CLOUD_PROVIDERS.items() if cfg.get("key_page")],
                   "warnings": _context_warnings()})


# --- Models depth (9.4) ------------------------------------------------------

def _context_warnings() -> list[dict]:
    """ask-once: the SELECTED model's context, when the server says,
    judged with setup's own bar (setup_steps.ROOM — setup_quick's warning
    line in the app's words). Empty when fine, unknown, or cloud."""
    out: list[dict] = []
    try:
        from ..ctx_probe import running_window
        from ..config import resolve
        from ..first_run import _is_local
        from ..setup_steps import ROOM
        p = resolve(None)
        if p.base_url and _is_local(p.base_url):
            win = running_window(p.base_url, p.model)
            if win and win < ROOM:
                from ..model_facts import model_key, save_facts
                key = model_key(p.base_url, p.model)
                from ..model_facts import load
                previous = (load().get(key) or {}).get("context_warning") or {}
                if previous.get("shown_window") == win:
                    return []
                out.append({"level": "warn",
                            "text": f"{p.model} runs with a {win:,}-token window — "
                                    f"Aura works well from {ROOM:,}",
                            "fix": "review-models",
                            "profile": p.name,
                            "window": win})
                # model_facts is the native per-model memory for this one-time
                # question, not a second Desktop settings store.
                save_facts(key, {"context_warning": {"shown_window": win}})
    except Exception:                          # noqa: BLE001 - a warning is a courtesy
        return []
    return out


def new_chat_start(h, app, query) -> None:  # GET new-chat — what a new chat starts with
    from ..config import resolve
    from ..options import get as _oget
    d = resolve(getattr(app.runtimes, "profile_name", None) or None)
    _json(h, 200, {"model": d.model, "assist": str(_oget("assist.level") or "L2"),
                   "think": str(_oget("model.thinking") or "auto")})


def models_choices(h, app, query) -> None:  # GET models/choices?chat= — the model list
    """Every model that can be picked now, what each can do, and which one the
    chat and new chats use."""
    from ..config import resolve
    from ..connect import model_choices
    cid = str(query.get("chat") or "")
    rt = app.runtimes.get(cid) if app.runtimes is not None and cid else None
    p = rt.loop.llm.p if rt is not None else None
    d = resolve(getattr(app.runtimes, "profile_name", None) or None)
    _json(h, 200, {"choices": model_choices(),
                   "chat": {"setup": p.name, "model": p.model} if p is not None else None,
                   "default": {"setup": d.name, "model": d.model}})


def models_use(h, app, body) -> None:  # POST models/use {id, scope, chat_id?}
    mid = str(body.get("id", "")).strip()
    scope = str(body.get("scope", "chat")).strip()
    model = str(body.get("model") or "").strip()
    if not mid:
        _json(h, 400, {"ok": False, "error": "no model id"})
        return
    if scope == "sampling":
        from ..config import resolve
        from ..profile_store import get_profile
        from .. import sampling as SP
        from ..model_facts import model_key
        if get_profile(mid) is None:
            _json(h, 404, {"ok": False, "error": f"no model setup named {mid}"})
            return
        p = resolve(mid)
        key = model_key(p.base_url, p.model)
        choice = str(body.get("choice") or "")
        if choice not in ("maker", "aura"):
            _json(h, 400, {"ok": False, "error": "choice is maker or aura"})
            return
        previous = SP.choice(key)
        values, source = SP.find(p.base_url, p.model, p.api_key) if choice == "maker" else (
            previous.get("values") or {}, previous.get("source") or "")
        if choice == "maker" and not values:
            _json(h, 422, {"ok": False,
                           "error": source or "the maker publishes no usable sampling settings"})
            return
        sampling = {"choice": choice, "values": values, "source": source}
        preview = str(getattr(h, "headers", {}).get("X-Aura-Preview", "")) == "1"
        if not preview:
            SP.save(key, choice, values, source)
        _json(h, 200, {"ok": True, "preview": preview, "id": mid,
                       "sampling": sampling})
        return
    if scope == "helper":
        from .. import options as O
        from .. import helper as H
        try:
            O.set_("helper.model", mid, who="user")
        except Exception as exc:                     # noqa: BLE001 - invalid setup name
            _json(h, 400, {"ok": False, "error": str(exc)[:160]})
            return
        _json(h, 200, {"ok": True, "scope": "helper", "id": mid,
                       "state": H.state()})
        return
    if scope == "chat":
        chat_id = body.get("chat_id") or ""
        if not chat_id:
            _json(h, 400, {"ok": False,
                           "error": "chat_id is required to switch a chat's model"})
            return
        from .chats import chat_settings_post
        # Reuse the exact runtime/settings path used by CLI-backed chat actions.
        # Never infer a current chat or pretend to switch via a global flag.
        want = {"model": mid}
        if model:
            want["model_name"] = model
        chat_settings_post(h, app, chat_id, {"set": want})
        return
    if scope == "default":
        from ..profile_store import get_profile, set_active, set_profile
        cfg = get_profile(mid)
        if cfg is None:
            _json(h, 404, {"ok": False,
                           "error": f"no model setup named {mid} — add it first"})
            return
        if not (model or cfg.get("model")):
            _json(h, 422, {"ok": False,
                           "error": f"no model is chosen for {mid} yet — pick one from the list"})
            return
        if model and model != cfg.get("model"):
            set_profile(mid, activate=True, model=model)
        else:
            set_active(mid)
        if app.runtimes is not None:
            app.runtimes.default_model(mid)
        _json(h, 200, {"ok": True, "scope": "default",
                       "note": f"new chats start with {model or cfg['model']}"})
        return
    _json(h, 400, {"ok": False, "error": "scope is chat, default, sampling or helper"})


# a ping's estimated spend: a short prompt + a short answer, priced with the
# model's own recorded per-million rates (model_facts.price)
_PING_EST_IN, _PING_EST_OUT = 512, 64


def models_test(h, app, body) -> None:  # POST models/test {id|name}
    """Cost FIRST (est. tokens/cost from the recorded price), then one ping."""
    from ..config import resolve
    from ..model_facts import _PING, model_key, price
    target = str(body.get("id") or body.get("name") or "").strip()
    from ..profile_store import get_profile
    if target and get_profile(target) is None:
        _json(h, 404, {"ok": False, "error": f"no model setup named {target}"})
        return
    p = resolve(target or None)
    if not p.model:
        _json(h, 422, {"ok": False, "error": f"no model is chosen for {p.name} yet — pick one first"})
        return
    key = model_key(p.base_url, p.model)
    pr = price(key)
    if pr and pr.get("local"):
        from ..local_fit import cloud_models
        if p.model in cloud_models(p.base_url):
            pr = None                        # It runs in the maker's cloud: not known to be free
    est = {"tokens": _PING_EST_IN + _PING_EST_OUT,
           "cost_usd": None if pr is None else
           round((_PING_EST_IN * pr["in"] + _PING_EST_OUT * pr["out"]) / 1_000_000, 6)}
    if pr is None:
        est["note"] = "no price recorded for this model — set it on the model page"
    out = {"id": target or p.name, "est": est}
    if body.get("helper") is True:
        from .. import helper as H
        hp = H.profile(p)
        if hp is None:
            _json(h, 400, {"ok": False, "preview": False,
                           "error": "choose a helper model first"})
            return
        out["helper"] = {"model": hp.model, "name": hp.name}
        if str(getattr(h, "headers", {}).get("X-Aura-Preview", "")) == "1":
            _json(h, 200, {**out, "ok": True, "preview": True})
            return
        started = time.monotonic()
        result = H.check(hp, log=lambda _line: None)
        out["helper"] = result
        out["ok"] = True
        out["ms"] = int((time.monotonic() - started) * 1000)
        _json(h, 200, out)
        return
    if str(getattr(h, "headers", {}).get("X-Aura-Preview", "")) == "1":
        _json(h, 200, {**out, "preview": True})
        return
    t0 = time.monotonic()
    try:
        from ..llm import LLMClient
        res = LLMClient(p).chat(
            [{"role": "user", "content": "Call the ping tool with n=1."}],
            tools=[_PING], temperature=0, max_retries=1)
        out["ping"] = "ok"
        out["called_tool"] = any(t.get("name") == "ping" for t in res.tool_calls or [])
        out["reply"] = (res.content or "")[:120]
    except Exception as e:                     # noqa: BLE001 - an honest failure
        out["ping"] = "failed"
        out["error"] = " ".join(str(e).split())[:200]
    out["ms"] = int((time.monotonic() - t0) * 1000)
    from ..model_facts import save_facts
    save_facts(key, {"last_test": {"at": round(time.time(), 3),
                                  "ok": out["ping"] == "ok", "ms": out["ms"],
                                  "called_tool": bool(out.get("called_tool"))}})
    _json(h, 200, out)


def models_prompt_show(h, app, query) -> None:  # GET models/prompt
    from ..config import resolve
    from ..prompt_profiles import prompt_for
    p = resolve(None)
    _json(h, 200, {"model": p.model,
                   "origin": prompt_for(p.model, "Aura's prompt")[1],
                   "copy_file": prompt_copy_name(p.model),
                   "note": "every model gets Aura's prompt unchanged "
                           "(prompt_profiles.py); a reset only removes an old "
                           "tuned copy that is being ignored anyway"})


def prompt_copy_name(model: str) -> str:
    try:
        from ..prompt_profiles import copy_path
        return copy_path(model).name
    except Exception:                          # noqa: BLE001
        return ""


def models_prompt_reset(h, app, body) -> None:  # POST models/prompt
    from ..config import resolve
    from ..prompt_profiles import remove_copy
    p = resolve(None)
    gone = remove_copy(p.model)
    _json(h, 200, {"ok": True, "removed": bool(gone),
                   "note": "old tuned copy deleted" if gone
                           else "nothing to delete — the prompt was already Aura's own"})


def models_fallback(h, app, query) -> None:  # GET models/fallback
    from ..fallback import chain_for
    from ..profile_store import list_profiles
    chain = chain_for()
    configured = set(list_profiles())
    _json(h, 200, {"active": chain[0] if chain else "",
                   "chain": [{"name": n, "configured": n in configured,
                              "primary": i == 0} for i, n in enumerate(chain)],
                   })


def models_fallback_set(h, app, body) -> None:  # POST models/fallback {chain}
    from .. import options as O
    chain = [str(x).strip() for x in (body.get("chain") or []) if str(x).strip()]
    if not chain and body.get("clear") is not True:
        _json(h, 400, {"ok": False, "error": "no chain given — a list of model setup names"})
        return
    from ..profile_store import list_profiles
    have = list_profiles()
    bad = [n for n in chain if not (have.get(n) or {}).get("model")]
    if bad:
        _json(h, 400, {"ok": False, "error": "no model setup called " + ", ".join(bad)
                       if any(n not in have for n in bad)
                       else "no model is chosen for " + ", ".join(bad)})
        return
    try:
        O.set_("model.fallbacks", ", ".join(chain), who=str(body.get("who", "user")))
    except Exception as e:                     # noqa: BLE001
        _json(h, 400, {"ok": False, "error": str(e)[:120]})
        return
    _json(h, 200, {"ok": True, "chain": chain})


def models_localfit(h, app, query) -> None:  # GET models/localfit
    from ..config import resolve
    from ..first_run import _is_local
    from .. import local_fit
    hw = local_fit.hardware()
    out = {"hardware": hw, "says": local_fit.describe(hw),
           "classes": local_fit.size_classes(hw), "models": [], "note": ""}
    p = resolve(None)
    if p.base_url and _is_local(p.base_url):
        cloud = local_fit.cloud_models(p.base_url)
        for name, size in local_fit.installed(p.base_url):
            if name in cloud:
                out["models"].append({"name": name, "gb": None, "fit": "cloud",
                                      "why": "runs in the cloud, so it needs no memory here"})
                continue
            kind, why = local_fit.verdict(local_fit.need_gb(size), hw)
            out["models"].append({"name": name,
                                  "gb": round(size / GB_BYTES, 1) if size else None,
                                  "fit": kind, "why": why})
    else:
        out["note"] = "no local server configured — a fit verdict needs one"
    _json(h, 200, out)


GB_BYTES = 1024 ** 3


def models_proxy(h, app, query) -> None:  # GET models/proxy
    from .. import netproxy
    px = netproxy._PROXY
    if px is None:
        _json(h, 200, {"running": False, "refused": [],
                       "note": "It starts by itself with the first command that runs "
                               "in the safe box."})
        return
    _json(h, 200, {"running": True, "port": px.port,
                   "refused": list(px.refused),
                   "note": "refused hosts from this process — allow them with aura scope add"})


def models_proxy_set(h, app, body) -> None:  # POST models/proxy {enabled, confirm}
    """Start/stop the native scope proxy only after the visible yes-card."""
    from .. import netproxy

    enabled = body.get("enabled")
    if not isinstance(enabled, bool):
        _json(h, 400, {"ok": False, "error": "enabled is true or false"})
        return
    if body.get("confirm") is not True:
        _json(h, 422, {"ok": False, "error": "Confirm the scope proxy change first."})
        return
    if enabled:
        mediator = next((getattr(runtime, "m", None)
                         for runtime in (getattr(app.runtimes, "by_id", {}) or {}).values()
                         if getattr(runtime, "m", None) is not None), None)
        if mediator is None:                   # No chat yet: the project's saved list
            from types import SimpleNamespace
            from ..engagement import load_scope
            from ..mediator import Scope
            mediator = SimpleNamespace(scope=Scope.from_dict(load_scope(_eng(app))),
                                       scope_ok=set())
        from ..tools.shell import _site_ok_for
        px = netproxy.get(_site_ok_for(mediator))
        _json(h, 200, {"ok": True, "running": True, "port": px.port,
                       "refused": list(px.refused),
                       "note": "the native scope allow-list decides every proxied host"})
        return
    with netproxy._PROXY_LOCK:
        px = netproxy._PROXY
        if px is None:
            netproxy._PROXY = None
        else:
            try:
                px.server.shutdown()
                px.server.server_close()
            finally:
                netproxy._PROXY = None
    _json(h, 200, {"ok": True, "running": False, "refused": [],
                   "note": "the scope proxy is off — a later sandboxed command may start it again"})


def models_add(h, app, body) -> None:  # POST models/add
    """The exact base is retained, discovery must supply the selected model before
    profile storage, unusable keys/endpoints are refused, and keys never ride
    the reply.
    """
    from urllib.parse import urlsplit
    from ..providers import (CLOUD_PROVIDERS, detect_provider_from_key,
                             provider_for_url, unusable_key)
    from ..setup import _fetch_models
    from ..profile_store import set_profile
    base = str(body.get("base_url", ""))
    raw_key = str(body.get("key") or "").strip()
    unusable = unusable_key(raw_key) if raw_key else None
    if unusable:
        _json(h, 422, {"ok": False, "error": unusable})
        return
    detected = detect_provider_from_key(raw_key) if raw_key else None
    if detected and not base.strip():
        base = CLOUD_PROVIDERS[detected]["base_url"]
    if not base.strip():
        _json(h, 400, {"ok": False,
                       "error": "give an endpoint, or a key with a provider prefix Aura recognises"})
        return
    if "//" not in base:
        local = re.match(r"(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)([:/]|$)", base.strip())
        base = ("http://" if local else "https://") + base.strip()
    u = urlsplit(base)
    if not u.hostname:
        _json(h, 400, {"ok": False,
                       "error": "that isn't a URL — an endpoint looks like http://host:port/v1"})
        return
    if u.scheme not in ("http", "https"):
        _json(h, 400, {"ok": False,
                       "error": f"a {u.scheme}: address isn't a model endpoint (http/https only)"})
        return
    url = base
    provider = detected or provider_for_url(url) or (
        "local" if u.hostname in ("localhost", "127.0.0.1", "::1", "host.docker.internal")
        else "openai-compatible")
    ok, listed, err, code = _fetch_models(url, raw_key or None)
    if not ok and code == 404 and not url.rstrip("/").endswith("/v1"):
        again = _fetch_models(url.rstrip("/") + "/v1", raw_key or None)
        if again[0]:                         # The usual ending was left out
            url, (ok, listed, err, code) = url.rstrip("/") + "/v1", again
    if not ok:
        why = {401: "the server refused the key (HTTP 401) — check it and paste it again",
               403: "the server refused this key (HTTP 403) — it may not have access",
               404: "that address answers, but not with a list of models (HTTP 404) — "
                    "check the address"}.get(
            code, f"the server answered HTTP {code}" if code
            else "couldn't reach it — " + err)
        _json(h, 422, {"ok": False, "error": why})
        return
    if not listed:
        _json(h, 422, {"ok": False,
                       "error": "the server lists no models — nothing to add"})
        return
    if str(getattr(h, "headers", {}).get("X-Aura-Preview", "")) == "1":
        _json(h, 200, {"ok": True, "preview": True, "provider": provider,
                       "base_url": url, "models": listed})
        return
    requested = str(body.get("model", "")).strip()
    model = requested or listed[0]
    if model not in listed:
        _json(h, 422, {"ok": False,
                       "error": "the requested model is not in the discovered model list — nothing to add"})
        return
    if not model:
        _json(h, 422, {"ok": False,
                       "error": "the server lists no models — nothing to add"})
        return
    from ..setup import SCAN_TARGETS
    here = {urlsplit(t[1]).port: t[0] for t in SCAN_TARGETS}
    name = (here.get(u.port) or f"local-{u.port or 80}") if provider == "local" else \
        re.sub(r"[^A-Za-z0-9_-]+", "-", f"{provider}-{u.hostname}")[:60].strip("-")
    from ..profile_store import active_name, get_profile, list_profiles
    have = list_profiles()
    old = have.get(name) or {}
    if old.get("model") and (old.get("base_url"), old.get("model")) != (url, model):
        # Another model of this server is there already: both stay
        name = (name + "-" + re.sub(r"[^A-Za-z0-9_-]+", "-", model)).strip("-")[:90]
    fields = {"base_url": url, "model": model}
    if raw_key:
        fields["api_key"] = raw_key            # set_profile seals it into the keystore
    first = not (get_profile(active_name()) or {}).get("model")
    set_profile(name, activate=first, **fields)
    if first and app.runtimes is not None:
        app.runtimes.default_model(name)
    provider_help = CLOUD_PROVIDERS.get(provider, {})
    _json(h, 200, {"ok": True, "name": name, "provider": provider, "model": model,
                   "models": listed[:20], "key_stored": bool(raw_key),
                   "key_page": provider_help.get("key_page", ""),
                   "default": first,
                   "note": ("the key went into the keystore — the reply never carries it"
                            if raw_key else
                            "model discovery passed before storing the profile; no key was supplied")})


def models_price(h, app, body) -> None:  # POST models/price {key, in, out[, cached]}
    from ..model_facts import set_price
    try:
        rec = set_price(str(body["key"]), float(body["in"]),
                        float(body["out"]),
                        float(body["cached"]) if body.get("cached") is not None else None)
        _json(h, 200, {"ok": True, "price": rec})
    except Exception as e:                     # noqa: BLE001 - bad numbers
        _json(h, 400, {"ok": False, "error": str(e)})


def updates_check(h, app, query) -> None:  # GET updates — local status only
    """Read the install and retained releases; never contact a release service."""
    from .. import updater as U, __version__
    lay = U.layout() or {}
    target = U.rollback_target()
    can_update = lay.get("method") == "uv-tool"
    _json(h, 200, {
        "current": __version__, "kind": lay.get("kind") or "folder",
        "latest": None, "can_update": can_update, "rollback": target[0] if target else "",
        "how_to": "" if can_update else (
            "This Aura runs in a container: get the newer image to update."
            if lay.get("kind") == "container" else
            "This Aura wasn't installed with Aura's installer, so it can't update itself. "
            "Update it the way you installed it."),
        "page": f"https://github.com/{lay.get('repo') or U.DEFAULT_REPO}/releases/"
                + ("tag/beta" if U.path(lay) == "beta" else "latest"),
    })


def updates_release(h, app, query) -> None:  # GET updates/check — explicit check only
    from .. import updater as U
    lay = U.layout() or {}
    try:
        info = U.check(lay)
        if info.get("ok") and not info.get("newer"):
            info["said"] = U.nothing_newer(info)
        _json(h, 200, {**info, "can_update": lay.get("method") == "uv-tool"})
    except Exception as exc:                     # noqa: BLE001 - display the failed check
        _json(h, 200, {"ok": False, "can_update": False,
                       "error": str(exc)[:240]})


def updates_apply(h, app, body) -> None:  # POST updates/apply — confirmed only
    """."""
    from .. import updater as U
    if body.get("confirm") is not True:
        _json(h, 422, {"ok": False, "error": "Confirm this change to your Aura installation first."})
        return
    lay = U.layout() or {}
    if lay.get("method") != "uv-tool":
        _json(h, 422, {"ok": False,
                       "error": "This installation has no supported self-updater. Use the CLI package manager."})
        return
    operation = body.get("operation")
    try:
        if operation == "update":
            info = U.check(lay)
            if not info.get("ok"):
                _json(h, 422, {"ok": False, "error": info.get("error") or "The release could not be checked."})
                return
            if not info.get("newer"):
                _json(h, 200, {"ok": True, "changed": False,
                               "message": U.nothing_newer(info)})
                return
            if body.get("expected_sum") != info.get("sum"):
                _json(h, 409, {"ok": False,
                               "error": "The release changed since it was shown. Review the new release before updating."})
                return
            wheel = U.download(info)          # Core validates the package bytes
            result = U.install(wheel, info["latest"], lay)
        elif operation == "rollback":
            target = U.rollback_target()       # Also validates retained checksums
            if target is None:
                _json(h, 422, {"ok": False, "error": "No earlier verified package is kept here."})
                return
            version, wheel = target
            result = U.install(wheel, version, lay, verb="went back")
        else:
            _json(h, 400, {"ok": False, "error": "Unknown update operation."})
            return
    except Exception as exc:                     # noqa: BLE001 - no change is claimed on errors
        _json(h, 422, {"ok": False, "error": str(exc)[:240]})
        return
    _json(h, 200, {"ok": bool(result.get("ok")), "result": result,
                   "accepted": bool(result.get("ok")),
                   "restart_required": bool(result.get("ok")),
                   "changed": bool(result.get("ok") and result.get("now"))})


def licenses_list(h, app, query) -> None:  # GET licenses
    from importlib.metadata import distributions
    rows = []
    for d in distributions():
        name = d.metadata.get("Name", "")
        if not name:
            continue
        rows.append({"name": name, "version": d.version,
                     "licence": (d.metadata.get("License-Expression")
                                 or d.metadata.get("License") or "?").split("\n")[0][:60]})
    _json(h, 200, {"licences": sorted(rows, key=lambda r: r["name"].lower())})


# --- First start (B.1) -------------------------------------------------------

def setup_state(h, app, query) -> None:  # GET setup — the board with REAL checks
    from ..setup_steps import STEPS, context
    eng = _eng(app)
    steps = []
    try:
        try:
            ctx = context()
        except Exception:                      # noqa: BLE001 - a dry home: the board still renders
            ctx = None
        for st in STEPS:
            try:
                proof = st.check(ctx)
                done, note = bool(proof.ok), str(getattr(proof, "note", ""))
            except Exception as e:                 # noqa: BLE001 - a step's check may need data
                done, note = False, str(e)[:80]
            steps.append({"id": st.id, "title": st.title, "done": done, "note": note,
                          "later": st.later})
    except Exception:                          # noqa: BLE001
        steps = []
    _json(h, 200, {"steps": steps, "fresh": not (eng / "sessions").exists()})

def fix_card(exc: BaseException, base_url: str | None = None) -> dict:
    """Guided errors → the fix card shape (11.1, arch): what/why/fix. The card's
    button runs its action only after the user's yes.
    """
    try:
        whats = explain_error(exc, base_url)
    except Exception:                          # noqa: BLE001 - the card must always draw
        whats = []
    what = whats[0] if whats else type(exc).__name__
    # The card shows the message itself; the terminal's "error : Name:" label is not for people.
    what = re.sub(r"^error\s*:\s*[A-Za-z_][\w.]*:\s*", "", what)
    try:
        why = _plain_why(exc)
    except Exception:                          # noqa: BLE001
        why = ""
    try:
        fix_line = _card_fix(exc)
    except Exception:                          # noqa: BLE001
        fix_line = ""
    if not fix_line:
        fix_line = "FIX    see the model page"
    # the fixed action list the engine knows (11.1): each runs only after a yes
    actions = {
        "set the key": {"action": "open-safety-keys"},
        "fix the URL": {"action": "open-models"},
        "start the server": {"action": "hint-only"},
        "pip install": {"action": "hint-only"},
        "wait a minute": {"action": "hint-only"},
    }
    chosen = next((v for k, v in actions.items() if fix_line.lower().find(k.lower()) >= 0),
                  {"action": "hint-only"})
    return {"what": what, "why": why, "fix_line": fix_line, "fix": chosen,
            "tone": list(_TONE_FIXES)}


def notify_tier(h, app, query) -> dict:  # 11.2 — push | digest | silent
    from ..notify import pick_tier
    kind = str(query.get("kind", "fyi"))
    _json(h, 200, {"kind": kind, "tier": pick_tier(kind)})


# --- health/developer rows (9.5.4, 9.5.5, 9.5.6, 9.5.8) ---------------------

_BOOT = time.time()          # Module import ≈ when the app server came up
_SELFCAP_BYTES = 200_000     # The selftest reply is size-capped


def _maintenance_action(h, app, body) -> None:
    """."""
    from ..doctor_checks import run_checks
    operation = str(body.get("operation") or "selftest")
    preview = str(getattr(h, "headers", {}).get("X-Aura-Preview", "")) == "1"
    if body.get("confirm") is False:
        _json(h, 422, {"ok": False, "error": "Confirm the maintenance action first."})
        return
    if operation == "doctor_fix":
        rows, _ = run_checks(fix=False)
        selected = str(body.get("name") or "")
        fixable = [row for row in rows if not row.get("ok") and row.get("fixable")]
        if selected and not any(row.get("name") == selected for row in fixable):
            _json(h, 422, {"ok": False,
                           "error": "That doctor check has no supported automatic fix."})
            return
        if preview:
            _json(h, 200, {"ok": True, "preview": True,
                           "checks": fixable,
                           "note": "Confirmation runs doctor_checks.run_checks(fix=True) for its supported fixes."})
            return
        if body.get("confirm") is not True:
            _json(h, 422, {"ok": False, "error": "Confirm the doctor fixes first."})
            return
        checks, fixed = run_checks(fix=True)
        still = next((c for c in checks if selected and c.get("name") == selected and not c.get("ok")), None)
        _json(h, 200, {"ok": still is None, "checks": checks, "fixed": fixed,
                       **({"error": still.get("detail") or "It couldn't be fixed."} if still else {})})
        return
    if operation == "storage_sweep":
        from .. import options as O
        from .. import storage
        from ..paths import aura_home
        days = int(body.get("days") or O.get("storage.sweep_days") or 30)
        candidates = storage.exhaust_files(aura_home(), days)
        if preview:
            _json(h, 200, {"ok": True, "preview": True,
                           "would_remove": {"files": len(candidates),
                                            "bytes": sum(size for _, size, _ in candidates),
                                            "days": days},
                           "lines": storage.preview(aura_home(), None, days)})
            return
        if body.get("confirm") is not True:
            _json(h, 422, {"ok": False, "error": "Confirm the storage sweep first."})
            return
        removed = 0
        freed = 0
        lines = storage.sweep(aura_home(), None, days)
        for path, size, _ in candidates:
            if not path.exists():
                removed += 1
                freed += size
        _json(h, 200, {"ok": True, "removed": removed, "freed_bytes": freed,
                       "lines": lines})
        return
    _json(h, 400, {"ok": False, "error": "Unknown maintenance operation."})


def selftest_run(h, app, body) -> None:  # POST safety/selftest
    """Run engine/selftest.py's REAL checks against this installation, the
    same offline matrix a release must pass. The reply is capped: each check's
    detail truncates first, then whole rows shed, until the JSON fits."""
    operation = str(body.get("operation") or "selftest")
    if operation != "selftest":
        _maintenance_action(h, app, body)
        return
    # Its own process, like the terminal's: the checks swap the key store and
    # the pblock folder, which must never happen under a chat that is running.
    import os
    import subprocess
    started = time.time()
    try:
        here = str(Path(__file__).resolve().parents[2])
        env = dict(os.environ, PYTHONUTF8="1")
        env["PYTHONPATH"] = os.pathsep.join(p for p in (here, env.get("PYTHONPATH", "")) if p)
        done = subprocess.run([sys.executable, "-m", "aura_agent", "selftest", "--json"], env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        rows = json.loads(done.stdout.strip().splitlines()[-1])
    except Exception as e:                     # noqa: BLE001 - the card still draws
        _json(h, 200, {"ok": False, "seconds": round(time.time() - started, 1),
                       "checks": [], "error": f"{type(e).__name__}"})
        return
    payload = {"ok": all(r["ok"] for r in rows),
               "seconds": round(time.time() - started, 1), "checks": rows}
    blob = json.dumps(payload, default=str)
    while len(blob) > _SELFCAP_BYTES and rows:  # Cap: details shrink, then rows
        if any(r["detail"] for r in rows):
            for r in rows:
                r["detail"] = r["detail"][:100]
        else:
            rows = rows[:max(1, len(rows) // 2)]
        blob = json.dumps(payload, default=str)
    _json(h, 200, payload)


def import_candidates(h, app, query) -> None:  # GET safety/import-candidates
    """NAMES + SIZES only — no contents, no key values ever cross this route.
    """
    from ..setup_steps import _AGENT_NAMES, find_agents
    try:
        found = find_agents()                   # Empty dict on a machine with none
    except Exception:                           # noqa: BLE001 - a strange home layout
        found = {}
    rows = []
    for agent, d in found.items():
        rows.append({
            "agent": agent,
            "name": _AGENT_NAMES.get(agent, agent),
            "where": d.get("where", ""),
            "sizes": {
                "instructions": sum(len(t) for _, t in d.get("instructions", [])),
                "memory": sum(len(t) for _, t in d.get("memory", [])),
                "mcp": len(d.get("mcp", {})),
                "project_mcp": len(d.get("project_mcp", {})),
                "keys": len(d.get("keys", {})),
            },
        })
    _json(h, 200, {"candidates": rows, "note": "names and sizes only"})


def import_preview(h, app, body) -> None:  # POST safety/import-preview {home?}
    """WHAT would come over from one agent home: categories, counts and names.
    Never a key's value; nothing moves."""
    from ..rules_import import tokens
    from ..setup_steps import _AGENT_NAMES, find_agents
    home = str(body.get("home") or "").strip()
    if home:
        p = Path(home).expanduser()
        if not p.is_dir():
            _json(h, 400, {"ok": False, "error": f"no such folder: {home}"})
            return
        found = find_agents(home=p)
    else:
        found = find_agents()
    agents_out = []
    for agent, d in found.items():
        would = []
        ins = d.get("instructions") or []
        mem = d.get("memory") or []
        mcp = d.get("mcp") or {}
        pm = d.get("project_mcp") or {}
        keys = d.get("keys") or {}
        if ins:
            would.append({"kind": "instructions", "count": len(ins),
                          "bytes": sum(len(t) for _, t in ins)})
        if mem:
            would.append({"kind": "memory — what it knows about you", "count": len(mem),
                          "bytes": sum(len(t) for _, t in mem)})
        if mcp:
            would.append({"kind": "MCP servers", "count": len(mcp), "names": sorted(mcp)})
        if pm:
            would.append({"kind": "MCP servers in projects", "count": len(pm),
                          "names": sorted({n for v in pm.values() for n in v})})
        if keys:
            would.append({"kind": "keys", "count": len(keys), "names": sorted(keys)})
        agents_out.append({"agent": agent, "name": _AGENT_NAMES.get(agent, agent),
                           "where": d.get("where", ""), "would_move": would,
                           "rules_tokens": tokens(ins + mem),
                           "not_brought": list(d.get("not", []))})
    _json(h, 200, {"home": home or str(Path.home()),
                   "agents": agents_out,
                   "note": "shows what would come over; nothing has moved"})


def import_rules(h, app, body) -> None:  # POST safety/import-rules {agent}
    """The rules the person wrote for that agent, for them to tick: their model
    reads the files (the page says what that costs first). Nothing is saved."""
    from .. import rules_import as RI
    from ..pblocks import personal_ready
    from ..setup_steps import find_agents
    from ..setup_ui import plain_error
    d = find_agents().get(str(body.get("agent") or ""))
    if d is None:
        _json(h, 404, {"ok": False, "error": "that agent isn't on this computer"})
        return
    if not personal_ready():
        _json(h, 422, {"ok": False, "error": "Persona isn't ready yet. Turn it on in Persona first."})
        return
    try:
        got = RI.find(d["instructions"] + d["memory"], RI.model())
    except Exception as exc:                     # noqa: BLE001 - the model didn't answer
        _json(h, 200, {"ok": False, "error": f"The rules couldn't be read: {plain_error(exc)}"[:300]})
        return
    _json(h, 200, {"ok": True, "rules": got["rules"], "left_out": len(got["refused"])})


def import_run(h, app, body) -> None:  # POST safety/import {agent, items, rules, confirm}
    """Bring the ticked things over: the terminal's own import (`aura setup
    import`), its backup first and its read-back after."""
    from .. import setup_steps as SS
    if body.get("confirm") is not True:
        _json(h, 422, {"ok": False, "error": "Confirm the import first."})
        return
    agent = str(body.get("agent") or "")
    found = SS.find_agents()
    if agent not in found:
        _json(h, 404, {"ok": False, "error": "that agent isn't on this computer"})
        return
    ctx = {"_agents": {agent: found[agent]}}
    ans = {f"import.{agent}.{w}": "on" for w in body.get("items") or []}
    rules = [str(r) for r in body.get("rules") or []]
    if rules:
        from ..rules_import import allowed
        files = found[agent]["instructions"] + found[agent]["memory"]
        if not all(any(allowed(r, t) for _, t in files) for r in rules):
            _json(h, 422, {"ok": False, "error": "A rule isn't in that agent's files any more. Look again."})
            return
        ctx["_rules"] = {agent: rules}
        ans |= {f"import.{agent}.text": "on",
                f"import.{agent}.rules": " ".join(f"r{i}" for i in range(len(rules)))}
    try:
        lines = SS._import_save(ctx, ans)
        proof = SS._import_check(ctx)
    except (OSError, ValueError) as exc:
        _json(h, 422, {"ok": False, "error": f"The import stopped: {str(exc)[:200]}"})
        return
    said = [ln.removeprefix(f"{agent}: ") for ln in lines if not ln.startswith("backup first: ")]
    if said:
        said.append("A backup was saved first.")
    _json(h, 200, {"ok": bool(proof.ok), "done": said,
                   "error": "" if proof.ok else f"{proof.evidence} ({proof.missing})"[:300]})


def _channels_path(app) -> Path:
    """The native engagement gateway store (never the retired channels.json)."""
    return _eng(app) / "gateway.json"


def telegram_chat(h, app, body) -> None:  # POST channels/telegram-chat {secret}
    """The chat of the newest message the bot got, so nobody has to look up a
    chat number (what `aura setup away` does)."""
    from ..setup_steps import telegram_chat_id
    chat, who = telegram_chat_id(str(body.get("secret") or "").strip())
    if chat is None:
        _json(h, 200, {"ok": False, "error": who})
        return
    _json(h, 200, {"ok": True, "chat_id": chat, "name": who})


def _channel_validate(kind: str, url: str) -> str:
    """Validate a webhook-shaped target without contacting it."""
    from urllib.parse import urlparse
    from ..gateway import CHANNELS
    if kind not in CHANNELS:
        return "kind must be telegram, discord, slack, webhook or outbox"
    if kind == "outbox":
        return ""
    if not url and kind != "telegram":
        return "no url given"
    if url:
        sp = urlparse(url)
        if sp.scheme not in ("http", "https") or not sp.netloc:
            return "not a webhook-shaped URL — want scheme://host/path"
    return ""


def _native_channels(app) -> list[dict]:
    from .. import gateway
    eng = _eng(app)
    cfg = gateway._config(eng)
    health = gateway._health()
    now = time.time()
    rows = []
    for kind in gateway.CHANNELS:
        selected = cfg.get(kind) or {}
        target = gateway._target_key(kind, selected)
        state = health.get(target) or {}
        rows.append({
            "kind": kind,
            "configured": kind == "outbox" or bool(selected),
            "available": kind == "outbox" or bool(selected),
            "offline_queue": kind == "outbox",
            "field_names": sorted(selected) if kind != "outbox" else [],
            "secret_stored": any(k in gateway._SECRET_FIELDS for k in selected),
            "off": bool(state.get("off")),
            "paused": float(state.get("open_until") or 0) > now,
            "failures": int(state.get("fails") or 0),
        })
    return rows


def channels_list(h, app, query) -> None:  # GET channels
    _json(h, 200, {"channels": _native_channels(app),
                   "gateway_command": "aura gateway",
                   "send_test": "shared_native_transport",
                   "phone_note": "phone approval cards answer the same native "
                                 "approval sessions as aura approve/reject"})


def channels_register(h, app, body) -> None:  # POST channels — native gateway records
    kind = str(body.get("kind", "")).strip()
    url = str(body.get("url", "")).strip()
    secret = str(body.get("secret") or "")
    prob = _channel_validate(kind, url)
    if prob:
        _json(h, 400, {"ok": False, "error": prob})
        return
    if body.get("confirm") is not True:
        _json(h, 422, {"ok": False, "error": "Confirm the channel registration first."})
        return
    from .. import gateway
    try:
        # The profile's, so every project has it and questions reach the phone
        channel = gateway.register(
            None, kind, url=url, secret=secret,
            chat_id=str(body.get("chat_id") or "").strip())
    except ValueError as exc:
        message = str(exc)
        status = 422 if "could not be stored" in message or "not changed" in message else 400
        _json(h, status, {"ok": False, "error": message})
        return
    _json(h, 200, {"ok": True, "channel": channel,
                   "note": "stored in the native gateway configuration and keystore"})


def channels_delete(h, app, body) -> None:
    """."""
    kind = str(body.get("kind") or "").strip()
    if body.get("confirm") is not True:
        _json(h, 422, {"ok": False, "error": "Confirm the channel removal first."})
        return
    from .. import gateway
    try:
        # One that was added for a single project goes too
        removed = any([gateway.remove(place, kind) for place in (None, _eng(app))])
    except ValueError as exc:
        _json(h, 400, {"ok": False, "error": str(exc)})
        return
    except OSError:
        _json(h, 500, {"ok": False, "error": "the channel could not be removed"})
        return
    _json(h, 200, {"ok": removed, "removed": removed, "kind": kind,
                   "note": "removed the native channel and its credentials" if removed
                           else "no native channel is configured with that kind"})


def channels_test(h, app, body) -> None:
    """Deliver one real probe through the shared gateway after confirmation."""
    kind = str(body.get("kind", "")).strip()
    if body.get("confirm") is not True:
        _json(h, 422, {"ok": False, "tested": False, "pinged": False,
                       "error": "Confirm the channel test first."})
        return
    from .. import gateway
    result = gateway.deliver_message(
        "gateway probe from Aura", kind, eng=_eng(app), _force=True)
    delivered = bool(result.get("ok"))
    if delivered and kind != "outbox":
        gateway.reset_health(kind)
    _json(h, 200, {"ok": delivered, "tested": True,
                   "queued": delivered and kind == "outbox",
                   "pinged": delivered and kind != "outbox",
                   "delivered": delivered,
                   "where": result.get("where", ""),
                   "detail": result.get("detail", "")})


def phone_approvals_list(h, app, query) -> None:
    """Pending native approval sessions eligible for the phone-style cards."""
    from .. import approvals
    eng = _eng(app)
    now = time.time()
    rows = []
    for row in approvals.load_pending(eng):
        approval_id = str(row.get("id") or "")
        try:
            expires = float(row.get("expires_ts") or 0)
        except (TypeError, ValueError):
            continue
        if (not approval_id or expires <= now
                or approvals.answer_path(eng, approval_id).exists()):
            continue
        rows.append({key: row.get(key) for key in
                     ("id", "tool", "grade", "target", "intent", "created_ts", "expires_ts")})
    _json(h, 200, {"approvals": rows,
                   "note": "the same native approval sessions answered by aura approve/reject"})


def phone_approval_answer(h, app, body) -> None:
    """Answer a native waiting approval once, after the explicit yes-card."""
    from .. import approvals
    eng = _eng(app)
    approval_id = str(body.get("id") or "")
    if body.get("confirm") is not True:
        _json(h, 422, {"ok": False, "error": "Confirm this approval decision first."})
        return
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", approval_id):
        _json(h, 404, {"ok": False, "error": "no open approval with that id"})
        return
    answer_file = approvals.answer_path(eng, approval_id)
    if answer_file.exists():
        _json(h, 409, {"ok": False, "error": "this approval already has a decision"})
        return
    pending = approvals._p(eng, approval_id)
    try:
        record = json.loads(pending.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _json(h, 404, {"ok": False, "error": "no open approval with that id"})
        return
    try:
        expires = float(record.get("expires_ts") or 0)
    except (TypeError, ValueError):
        _json(h, 422, {"ok": False, "error": "the native approval record is not valid"})
        return
    if expires <= time.time():
        _json(h, 410, {"ok": False, "error": "this approval has expired"})
        return
    approved = body.get("decision") == "approve"
    try:
        note = approvals.answer(
            approval_id, approved, str(body.get("reason") or "")[:300], first=eng)
    except OSError:
        _json(h, 500, {"ok": False, "error": "the approval decision could not be recorded"})
        return
    if note.startswith("no open approval"):
        _json(h, 404, {"ok": False, "error": note})
        return
    if not answer_file.exists():
        _json(h, 500, {"ok": False, "error": "the native approval session did not record the decision"})
        return
    _json(h, 200, {"ok": True, "id": approval_id,
                   "outcome": "approved" if approved else "rejected",
                   "note": "the native waiting approval now has your decision"})


def dev_regress_list(h, app, query) -> None:  # GET dev/regress
    """."""
    from .. import regress as RG
    rows = RG.names()
    _json(h, 200, {"names": rows, "recordings": [{"name": name} for name in rows]})


def dev_regress_record(h, app, body) -> None:  # POST dev/regress/record
    from .. import regress as RG
    if body.get("confirm") is not True:
        _json(h, 422, {"ok": False, "error": "Confirm the live recording first."})
        return
    name = str(body.get("name") or "")
    task = str(body.get("task") or "")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", name):
        _json(h, 400, {"ok": False, "error": "Use a simple recording name."})
        return
    if not task.strip():
        _json(h, 400, {"ok": False, "error": "Give the native recording a task."})
        return
    try:
        doc = RG.record(name, task, Path(_workspace(app)))
    except Exception as exc:                         # noqa: BLE001 - native failure rides back
        _json(h, 422, {"ok": False, "recorded": False, "error": str(exc)[:400]})
        return
    outcome = dict(doc.get("outcome") or {})
    _json(h, 200, {"ok": True, "recorded": True, "name": doc.get("name", name),
                   "replies": len(doc.get("replies") or []),
                   "run": {**outcome, "ok": not bool(outcome.get("error"))}})


def dev_regress_run(h, app, body) -> None:  # POST dev/regress/run
    from .. import regress as RG
    if body.get("confirm") is not True:
        _json(h, 422, {"ok": False, "error": "Confirm the replay first."})
        return
    requested = body.get("names") or RG.names()
    names = [str(name) for name in requested]
    if not names:
        _json(h, 422, {"ok": False, "error": "No native recordings exist to replay."})
        return
    known = set(RG.names())
    unknown = [name for name in names if name not in known]
    if unknown:
        _json(h, 404, {"ok": False, "error": "Unknown recording: " + unknown[0]})
        return
    results = []
    try:
        for name in names:
            results.append(RG.replay(name))
    except Exception as exc:                         # noqa: BLE001
        _json(h, 422, {"ok": False, "error": str(exc)[:400], "results": results})
        return
    changed = sum(1 for result in results if not result.get("same"))
    _json(h, 200, {"ok": changed == 0, "changed": changed, "results": results})


def dev_training_export(h, app, body) -> None:  # POST dev/training/export
    if body.get("confirm") is not True:
        _json(h, 422, {"ok": False, "error": "Confirm the scrubbed training export first."})
        return
    from ..trajectories import dataset_stats, export_trajectories
    try:
        dest = export_trajectories(_eng(app))
        stats = dataset_stats(dest)
    except Exception as exc:                         # noqa: BLE001
        _json(h, 422, {"ok": False, "error": str(exc)[:400]})
        return
    _json(h, 200, {"ok": True, "name": dest.name, "stats": stats,
                   "note": "canonical native trajectory export; secrets scrubbed before writing"})


def _dev_eval_results() -> list[dict]:
    from ..evals import auto
    rows = []
    directory = auto._dir()
    for path in sorted(directory.glob("*.json")) if directory.is_dir() else []:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            rows.append({"name": path.name, "model": doc.get("model"),
                         "started": doc.get("started"), "passed": doc.get("passed", 0),
                         "total": len(doc.get("tasks") or []), "score": doc.get("score", 0),
                         "tokens": doc.get("tokens", 0)})
        except (OSError, ValueError, TypeError):
            rows.append({"name": path.name, "error": "native result could not be read"})
    return rows


def dev_eval_list(h, app, query) -> None:  # GET dev/eval
    from ..evals import runner as R
    rows = [{"id": task["id"], "category": task["category"], "prompt": task["prompt"]}
            for task in R.select()]
    _json(h, 200, {"tasks": rows, "results": _dev_eval_results()})


def dev_eval_check(h, app, body) -> None:  # POST dev/eval/check
    from ..evals import runner as R
    from ..evals.suite import SUITE
    tasks = R.select(list(body.get("tasks") or []))
    if not tasks:
        _json(h, 422, {"ok": False, "error": "No native eval tasks match."})
        return
    rows = R.check_suite(tasks)
    bad = sum(1 for row in rows if not row.get("ok"))
    _json(h, 200, {"ok": bad == 0, "rows": rows,
                   "summary": f"{SUITE}: {len(rows) - bad}/{len(rows)} tasks valid"})


def dev_eval_run(h, app, body) -> None:  # POST dev/eval/run
    if body.get("confirm") is not True:
        _json(h, 422, {"ok": False, "error": "Confirm the native eval run and its model cost first."})
        return
    from ..evals import auto, runner as R
    tasks = R.select(list(body.get("tasks") or []))
    if not tasks:
        _json(h, 422, {"ok": False, "error": "No native eval tasks match."})
        return
    try:
        doc = R.run_suite(tasks, None, keep=False)
    except Exception as exc:                         # noqa: BLE001
        _json(h, 422, {"ok": False, "error": str(exc)[:400]})
        return
    if doc.get("aborted"):
        _json(h, 422, {"ok": False, "error": doc["aborted"], "result": doc})
        return
    saved = auto.save(doc)
    _json(h, 200, {"ok": True, "name": saved.name, "result": doc})


def dev_eval_compare(h, app, body) -> None:  # POST dev/eval/compare
    from ..evals import auto, runner as R
    names = [str(body.get(key) or "") for key in ("before", "after")]
    if any(not name.endswith(".json") or "/" in name or "\\" in name for name in names):
        _json(h, 400, {"ok": False, "error": "Choose result file names from the native eval list."})
        return
    docs = []
    for name in names:
        path = auto._dir() / name
        if not path.is_file():
            _json(h, 404, {"ok": False, "error": f"No native eval result named {name}."})
            return
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(doc, dict):
                raise ValueError("not an eval result")
            docs.append(doc)
        except (OSError, ValueError) as exc:
            _json(h, 422, {"ok": False, "error": f"{name}: {exc}"[:400]})
            return
    _json(h, 200, {"ok": True, "lines": R.compare(docs[0], docs[1])})


def dev_page(h, app, query) -> None:  # GET dev — read-only, no secrets
    """Version, uptime, route count, last 10 bus events. Events ride as
    kind/time only — their payloads can carry anything, so none of it crosses."""
    from .. import __version__
    from .routes import ROUTES
    events = []
    try:
        for ev in app.runtimes.bus.recent(10):
            events.append({"id": ev.id, "kind": ev.kind,
                           "chat": ev.chat or "", "ts": round(ev.ts, 3)})
    except Exception:                           # noqa: BLE001 - no bus yet: empty page
        events = []
    _json(h, 200, {"version": str(__version__),
                   "uptime_s": round(time.time() - _BOOT, 1),
                   "route_count": len(ROUTES),
                   "events": events,
                   "note": "read-only — no secrets, nothing here changes state"})
