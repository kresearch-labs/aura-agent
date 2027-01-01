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


def model_choices() -> list[dict]:
    """Every model the user can pick now, one group per model setup:
    {setup, model, answers, why, tools, thinking, vision, cloud, context, uses}.
    context: the most the model takes; uses: the size the user saved for it.
    A setup that doesn't answer keeps its own model, marked so; an app nobody
    set up (no model chosen) that is off is left out."""
    from concurrent.futures import ThreadPoolExecutor
    from .ctx_probe import server_models
    profiles = {n: c for n, c in list_profiles().items() if c.get("base_url")}
    pairs = [(c["base_url"], c.get("api_key")) for c in profiles.values()]
    with ThreadPoolExecutor(max_workers=2) as pool:
        asked, known = pool.submit(fetch_all, pairs), pool.submit(_facts_of, pairs, server_models)
        seen, facts = asked.result(), known.result()
    out, had = [], set()
    # The user's own setups first; two setups of one server list it once
    for name, cfg in sorted(profiles.items(), key=lambda x: not x[1].get("model")):
        pair = (cfg["base_url"], cfg.get("api_key"))
        server = (pair[0].rstrip("/").replace("//localhost", "//127.0.0.1"), pair[1])
        ok, models, err, code = seen[pair]
        own = cfg.get("model") or ""
        if ok:
            ids = [m for m in dict.fromkeys(([own] if own in models else []) + models)
                   if (server, m) not in had]
            had.update((server, m) for m in ids)
        else:
            ids = [own] if own else []
        why = "" if ok else ("needs its key" if code in (401, 403) else "not answering")
        sizes = {**(cfg.get("context_sizes") or {}), **({own: cfg["context_length"]} if cfg.get("context_length") else {})}
        for m in ids:
            out.append({"setup": name, "model": m, "answers": ok, "why": why,
                        **{k: None for k in ("tools", "thinking", "vision", "cloud", "context")},
                        **facts.get(pair, {}).get(m, {}), "uses": int(sizes.get(m) or 0) or None})
    return out


def _facts_of(pairs: list, ask) -> dict:
    from concurrent.futures import ThreadPoolExecutor
    want = list(dict.fromkeys(pairs))
    if not want:
        return {}
    with ThreadPoolExecutor(max_workers=min(8, len(want))) as pool:
        return dict(zip(want, pool.map(lambda t: ask(*t), want)))


def pick_by_prefix(fragment: str) -> str | None:
    frag = fragment.lower()
    for name in list_profiles():
        if frag in name.lower():
            return name
    return None
