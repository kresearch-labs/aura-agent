"""Bringing a resumed chat back as it was.

Everything the chat had comes back with it: its mode and assist level, the
folders the user added, the permissions they gave during the chat (a file, a
folder, a site, outside the box) and every "no". Nothing is asked again; a
permission never leaves its chat. With nobody at the keyboard (confirm=None)
permissions are left parked.
"""
from pathlib import Path
import time


def _allow_ttl():
    """The knob (chat.allow_ttl_days); 0 = never expires."""
    try:
        from .options import get as _get
        v = _get("chat.allow_ttl_days")
        return float(v) if v is not None else 0.0
    except Exception:                                      # noqa: BLE001
        return 0.0


GRANT_KEYS = ("outside_box_ok", "granted_files", "granted_dirs",
              "granted_sites", "granted_runs", "granted_keys")


def capture_authorization(m) -> dict:
    """An immutable-by-convention, mutably disjoint mediator baseline."""
    return {
        "mode": m.mode,
        "assist": m.assist,
        "sandbox_on": m.sandbox_on,
        "sandbox_auto": m.sandbox_auto,
        "outside_box_ok": bool(getattr(m, "outside_box_ok", False)),
        "outside_exact": set(m.outside_exact),
        "outside_ok": set(m.outside_ok),
        "scope_ok": set(getattr(m, "scope_ok", set())),
        "declined": set(m._declined),
        "cfg_ok": set(getattr(m, "_cfg_ok", set())),
        "chat_grants": set(getattr(m, "chat_grants", set())),
        "keys_ok": set(getattr(m, "keys_ok", set())),
    }


def reset_authorization(m, baseline: dict) -> None:
    """Reset chat-lived state without dropping project-wide saved folders."""
    from .outside import saved as saved_outside
    m.mode = baseline["mode"]
    m.assist = baseline["assist"]
    m.sandbox_on = baseline["sandbox_on"]
    m.sandbox_auto = baseline["sandbox_auto"]
    m.outside_box_ok = baseline["outside_box_ok"]
    m.outside_exact = set(baseline["outside_exact"])
    m.outside_ok = set(baseline["outside_ok"]) | set(saved_outside(m.root))
    m.scope_ok = set(baseline["scope_ok"])
    m._declined = set(baseline["declined"])
    m._cfg_ok = set(baseline["cfg_ok"])
    m.chat_grants = set(baseline.get("chat_grants", ()))
    m.keys_ok = set(baseline.get("keys_ok", ()))
    m.tried_in_box = set()


def restore_authorization(m, session, baseline: dict, *, confirm,
                          rewind: bool) -> dict:
    """Bind or rewind a session through the canonical authorization policy."""
    reset_authorization(m, baseline)
    saved = session.settings or {}
    if saved.get("mode") in ("act", "plan", "discuss"):
        m.mode = saved["mode"]
    if saved.get("assist") in ("L1", "L2", "L3"):
        m.assist = saved["assist"]
    out = apply_chat_state(m, session.chat_state, confirm=confirm,
                           ttl_days=0 if rewind else None)
    if out["clear"]:
        session.record_chat_state(out["clear"])
    m._cs = dict(session.chat_state or {})
    return out


def apply_chat_state(m, cs: dict, confirm=None, ttl_days=None) -> dict:
    """Apply the chat's recorded state to a live mediator.

    confirm: None (nobody here) or callable(heads: list[str]) -> bool.
    ttl_days: None = read the chat.allow_ttl_days knob; 0 disables expiry.
    Returns {"notes": [...], "clear": {...}|None, "pending": bool} — `clear` is the patch
    to record back into the chat when the carry-over was declined, so the
    next resume doesn't ask about dropped grants again. `pending` marks live
    grants deliberately left parked when nobody confirmed them now.
    """
    out: dict = {"notes": [], "clear": None, "pending": False}
    cs = dict(cs or {})
    if not cs:
        return out

    # ---- allowances expire (chat.allow_ttl_days) ------------------------
    # Grants ("always (this chat)") are aged from the record's stamp;
    # past the TTL they drop once — with a note — and the drop is
    # recorded (out["clear"]), so it happens once, not per boot. A "no"
    # is not an allowance: it binds until the chat dies.
    ttl = _allow_ttl() if ttl_days is None else float(ttl_days)
    ts = cs.get("stated_ts")
    if ttl and isinstance(ts, (int, float)) and ts > 0:
        age_days = (time.time() - float(ts)) / 86400.0
        if age_days > ttl:
            dropped = {k: (False if k == "outside_box_ok" else [])
                       for k in GRANT_KEYS if cs.get(k)}
            if dropped:
                day = time.strftime("%Y-%m-%d", time.localtime(float(ts)))
                out["notes"].append(
                    f"chat allowances from {day} expired — "
                    "they'll ask again")
                out["clear"] = dropped
                cs = {k: v for k, v in cs.items() if k not in GRANT_KEYS}

    # ---- preferences: silent ------------------------------------------
    # The sandbox flips restore like preferences — the chat keeps its own box
    # choice (never expired, never agent-set)
    if isinstance(cs.get("sandbox_box"), bool):
        m.sandbox_on = cs["sandbox_box"]
    if isinstance(cs.get("sandbox_auto"), bool):
        m.sandbox_auto = cs["sandbox_auto"]
    previously = cs.get("cfg_ok") or []
    if isinstance(previously, list):
        try:
            m._cfg_ok = {tuple(k) for k in previously}
        except Exception:                                  # noqa: BLE001
            m._cfg_ok = set()
    silent = []
    mode = cs.get("mode")
    if mode and getattr(m, "mode", None) != mode:
        m.mode = mode
        silent.append(f"{mode} mode")
    assist = cs.get("assist")
    if assist and getattr(m, "assist", None) != assist:
        m.assist = assist
        silent.append(str(assist))
    for d in cs.get("dirs_ok") or []:
        try:
            m.outside_ok.add(Path(d))
            silent.append(str(d))
        except Exception:                                  # noqa: BLE001
            pass
    for k in cs.get("declined") or []:
        try:
            m._declined.add(tuple(k))
        except Exception:                                  # noqa: BLE001
            pass
    if silent:
        out["notes"].append("back as it was: " + ", ".join(silent))

    # ---- chat-earned grants: armed only after one confirm -------------
    held: dict[str, tuple] = {}
    if cs.get("outside_box_ok"):
        held["commands may run on your computer (outside the sandbox)"] = \
            ("outside_box_ok", True)
    for f in cs.get("granted_files") or []:
        held[f"edits allowed to {f}"] = ("granted_files", f)
    for d in cs.get("granted_dirs") or []:
        held[f"the folder {d}"] = ("granted_dirs", d)
    for s in cs.get("granted_sites") or []:
        held[f"the site {s}"] = ("granted_sites", s)
    for r in cs.get("granted_runs") or []:
        what, _, rest = str(r).partition(":")
        held[{"run": f"running {rest.partition(':')[0][:60]}", "close": f"closing {rest}"}.get(
            what, "commands with the full network")] = ("granted_runs", r)
    for k in cs.get("granted_keys") or []:
        held[f"commands may use {k}"] = ("granted_keys", k)
    if not held:
        return out

    if confirm is None:                    # Nobody here: park, don't erase
        out["pending"] = True
        out["notes"].append("this chat's permissions are parked, they ask "
                            "again fresh (nobody here to carry them over)")
        return out

    heads = sorted(held)
    if not confirm(heads):
        clear: dict = {}
        for _head, (key, _val) in held.items():
            clear[key] = False if key == "outside_box_ok" else []
        if hasattr(m, "_cs"):
            m._cs.update(clear)
        out["notes"].append("not carried over — they will ask again fresh")
        out["clear"] = clear
        return out

    if cs.get("outside_box_ok"):
        m.outside_box_ok = True
    for f in cs.get("granted_files") or []:
        try:
            m.outside_exact.add(Path(f).resolve())
        except Exception:                                  # noqa: BLE001
            pass
    for d in cs.get("granted_dirs") or []:
        try:
            m.outside_ok.add(Path(d).resolve())
        except Exception:                                  # noqa: BLE001
            pass
    for s in cs.get("granted_sites") or []:
        if not hasattr(m, "scope_ok"):
            m.scope_ok = set()
        m.scope_ok.add(s)
    m.chat_grants = getattr(m, "chat_grants", set()) | set(cs.get("granted_runs") or [])
    m.keys_ok = getattr(m, "keys_ok", set()) | set(cs.get("granted_keys") or [])
    if hasattr(m, "_cs"):
        m._cs = dict(cs)       # Future grants accumulate on top of these
    out["notes"].append("carried over: " + "; ".join(heads))
    return out
