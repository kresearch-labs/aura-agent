"""Library routes (B.16): skills+trust, MCP connected apps, tool groups,
custom commands, hooks. Writes go through the engine's own modules."""

from __future__ import annotations

import json
from pathlib import Path

from .errors import Refused


def _json(h, code: int, payload: dict) -> None:
    h.answer(code, json.dumps(payload, default=str).encode("utf-8"),
             "application/json; charset=utf-8")


def _eng(app) -> Path:
    return Path(app.runtimes.eng)


# --- skills --------------------------------------------------------------

def skills_list(h, app, query) -> None:  # GET library/skills
    from .. import skills as S
    from .. import skill_curator as C
    from .. import skills_registry as SR
    from ..everyday import NAMES as EVERYDAY
    from ..skill_pick import outcomes
    from ..tools.packsign import trusted_publishers
    from ..paths import profile_path
    eng = _eng(app)
    loaded = S.load_skills(eng, with_off=True)
    off = S.turned_off()
    pinned = C.pinned(eng)
    picked = outcomes()
    publishers = trusted_publishers()
    by_name = {}
    # Loader rows cover built-in and plain skills. Pack rows come from the
    # canonical registries too: the loader deliberately omits untrusted packs,
    # but the Library must show them so their Trust control is reachable.
    for name, sk in loaded.items():
        if sk.get("pack_dir"):
            continue
        by_name[name] = {
            "name": name,
            "source": sk.get("source", "builtin"),
            "trusted": bool(sk.get("trusted", True)),
            "signed_by": sk.get("signed_by", ""),
            "desc": (sk.get("description") or "")[:120],
            "pinned": name in pinned,
            "outcome": picked.get(name) or {"runs": 0, "ok": 0},
            "everyday": name in EVERYDAY,      # Shown first
            "on": name not in off,
        }
    for registry in (profile_path("skills"), eng / "skills"):
        for pack in SR.list_packs(registry):
            name = pack["name"]
            manifest = {}
            if not (registry / name / "manifest.json").is_file():
                # No manifest = not a pack. In the project it is the person's
                # (or Aura's) own skill, listed above; in the shared folder
                # nothing vouches for it until they trust it.
                if registry == eng / "skills" or not (registry / name / S.SKILL_FILE).is_file():
                    continue
            try:
                manifest = json.loads(
                    (registry / name / "manifest.json").read_text(encoding="utf-8"))
                desc = (str(manifest.get("description") or "")[:120]
                        if pack["trusted"] else "Someone else wrote this. Read it before you trust it.")
            except (OSError, ValueError, TypeError):
                desc = ""
            publisher = publishers.get(str(manifest.get("public_key", "")).lower(), {})
            by_name[name] = {
                "name": name,
                "source": "pack",
                "trusted": bool(pack["trusted"]),
                "signed_by": publisher.get("name", ""),
                "desc": desc,
                "pinned": name in pinned,
                "outcome": picked.get(name) or {"runs": 0, "ok": 0},
                "on": name not in off,
                "brings": sorted(n for n, sk in loaded.items()
                                 if sk.get("pack_dir") and Path(sk["pack_dir"]).name == name
                                 and n != name),
            }
    rows = [by_name[name] for name in sorted(by_name)]
    # the curator board: put-aside units are restorable by name
    aside = []
    for root in C.roots(eng):
        adir = root / C.ARCHIVE
        if adir.is_dir():
            aside.extend(sorted(d.name for d in adir.iterdir() if d.is_dir()))
    _json(h, 200, {"skills": rows, "status": C.status(eng), "aside": aside})


def _skill_dir(app, name) -> Path | None:
    """Where the skill of this name is kept: the project, the profile, Aura's own."""
    from .. import skills as S
    from ..paths import profile_path
    for root in (_eng(app) / "skills", profile_path("skills"), S.BUILTIN_DIR):
        d = _canonical_pack_entry(root, name)
        if d is not None and d.is_dir():
            return d
    return None


def skills_read(h, app, query) -> None:  # GET library/skills/read?name=
    """The skill's own text, so a person can read it before trusting it."""
    name = str(query.get("name", ""))
    d = _skill_dir(app, name)
    if d is None:
        _json(h, 404, {"ok": False, "error": f"no skill named {name!r}"})
        return
    root = d.resolve()
    texts, others = [], []
    for p in sorted(d.rglob("*")):
        if not p.is_file() or p.name == "manifest.json":
            continue
        rel = p.relative_to(d).as_posix()
        try:
            inside = p.resolve().is_relative_to(root)
        except OSError:
            inside = False
        if inside and p.suffix.lower() == ".md" and len(texts) < 20:
            text = p.read_text(encoding="utf-8", errors="replace")
            texts.append({"path": rel, "text": text[:60_000], "cut": len(text) > 60_000})
        else:
            others.append(rel)
    texts.sort(key=lambda t: (t["path"].count("/"), t["path"] != "SKILL.md", t["path"]))
    _json(h, 200, {"ok": True, "name": name, "texts": texts, "others": others[:100]})


def skills_switch(h, app, body) -> None:  # POST library/skills/switch {name, on}
    """Use a skill or not. Nothing is moved, deleted or trusted by this."""
    from .. import skills as S
    name = str(body.get("name", ""))
    if name not in S.trusted_names(_eng(app)):
        _json(h, 404, {"ok": False, "error": f"no skill named {name!r}"})
        return
    S.switch_skill(name, bool(body.get("on", True)))
    _json(h, 200, {"ok": True, "name": name, "on": bool(body.get("on", True))})


def _canonical_pack_entry(registry: Path, name) -> Path | None:
    """Return the one named direct registry entry, or reject unsafe input.

    Validation happens before directory probes, pack listing, or adoption. In
    particular, an entry symlink is resolved too.
    """
    if (not isinstance(name, str) or not name or name in (".", "..")
            or "\x00" in name or "/" in name or "\\" in name
            or Path(name).is_absolute() or Path(name).name != name):
        return None
    registry = Path(registry)
    entry = registry / name
    try:
        root = registry.resolve(strict=False)
        resolved = entry.resolve(strict=False)
    except (OSError, RuntimeError):
        return None
    if resolved == root or resolved.parent != root or resolved.name != name:
        return None
    return entry


def skills_trust(h, app, body) -> None:  # POST library/skills/trust
    from .. import skill_curator as C
    raw_name = body.get("name", "")
    name = str(raw_name)
    trusted = bool(body.get("trusted", True))
    if not name:
        _json(h, 400, {"ok": False, "error": "no skill named"})
        return
    eng = _eng(app)
    # Restore is a curator operation, not adoption. Keep the same direct-name
    # and symlink-containment checks for archive and ordinary trust actions.
    for root in C.roots(eng):
        archived = _canonical_pack_entry(root / C.ARCHIVE, raw_name)
        if (_canonical_pack_entry(root, raw_name) is None
                or archived is None):
            _json(h, 400, {"ok": False, "error": "invalid canonical skill name"})
            return
        if trusted and archived.is_dir():
            note = C.restore(eng, name)
            _json(h, 200, {"ok": True, "name": name, "note": note})
            return
    if not trusted:
        note = C.archive(eng, name)
        _json(h, 200, {"ok": True, "note": note})
        return

    # Use the CLI's adopt operation, not its unrelated curator pin ledger:
    # adoption signs an audited import and records its verified fingerprint in
    # the same registry trust file consulted by the engine loader and children.
    from .. import packs as P
    from .. import skills_registry as SR
    from ..paths import profile_path
    local_entry = _canonical_pack_entry(eng / "skills", raw_name)
    if local_entry is None:
        _json(h, 400, {"ok": False, "error": "invalid canonical skill name"})
        return
    local = local_entry.is_dir()
    registry = eng / "skills" if local else profile_path("skills")
    entry = local_entry if local else _canonical_pack_entry(registry, raw_name)
    if entry is None:
        _json(h, 400, {"ok": False, "error": "invalid canonical skill name"})
        return
    if not entry.is_dir():
        _json(h, 404, {"ok": False, "error": f"no pack named {name!r}"})
        return
    row = next((row for row in SR.list_packs(registry) if row["name"] == name), None)
    if row and row["trusted"]:
        _json(h, 200, {"ok": True, "name": name, "note": "already trusted"})
        return
    out = P.adopt(entry.name, global_=not local, eng=eng if local else None)
    if not out.get("ok"):
        _json(h, 200, {"ok": False, "error": out.get("error", "adoption failed")})
        return
    _json(h, 200, {"ok": True, "name": name,
                   "fingerprint": out.get("fingerprint", ""),
                   "note": f"adopted {name}: signed with your key and trusted"})


def skills_import(h, app, body) -> None:  # POST library/skills/import
    """."""
    raw = str(body.get("source", "")).strip()
    if not raw and body.get("confirm"):
        _json(h, 400, {"ok": False, "error": "no plugin folder chosen"})
        return
    if not raw:                                # No folder named: ask with the computer's own window
        from .. import paths
        from ..uiserver import switch
        answer = switch.run(["pick"], profile=paths.profile_name(), timeout=None)
        if answer.get("error"):
            _json(h, 200, {"ok": False, "error": "the folder window can't open on this computer"})
            return
        raw = str(answer.get("folder") or "")
        if not raw:
            _json(h, 200, {"ok": False, "cancelled": True})
            return
    source = Path(raw).expanduser()
    plugin_json = source / ".claude-plugin" / "plugin.json"
    try:
        meta = json.loads(plugin_json.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        _json(h, 200, {"ok": False,
                       "error": "that folder isn't a Claude Code plugin (no .claude-plugin/plugin.json "
                                f"Aura can read: {type(error).__name__})"})
        return
    name = "".join(c for c in str(meta.get("name", source.name))
                   if c.isalnum() or c in "-_")[:40]
    if not name:
        _json(h, 200, {"ok": False, "error": "the plugin has no usable name"})
        return
    parts = [part for part in ("commands", "skills") if (source / part).is_dir()]
    kept = [part for part in ("hooks", "agents") if (source / part).is_dir()]
    servers = []
    if (source / ".mcp.json").is_file():
        try:
            servers = sorted((json.loads((source / ".mcp.json").read_text(
                encoding="utf-8")).get("mcpServers") or {}))
        except (OSError, ValueError, TypeError):
            servers = []
    preview = {"name": name, "source": str(source), "version": str(meta.get("version", "")),
               "description": str(meta.get("description", ""))[:300],
               "parts": parts, "kept_not_run": kept, "mcp_servers": servers}
    if not body.get("confirm"):
        _json(h, 200, {"ok": False, "preview": preview})
        return
    from .. import packs
    out = packs.import_plugin(source, global_=False, eng=_eng(app))
    if not out.get("ok"):
        _json(h, 200, {"ok": False, "error": out.get("error", "import failed")})
        return
    _json(h, 200, {"ok": True, "name": out["name"], "untrusted": True,
                   "parts": out.get("parts", []),
                   "kept_not_run": out.get("kept_not_run", []),
                   "mcp_servers": out.get("mcp_servers", []),
                   "note": f"{out['name']} was added. Read it, then press Trust to use it."})


def skills_find(h, app, query) -> None:  # GET library/find?q=
    """search the public skill sources; every hit carries its
    licence note. Offline sources come back as notes, not a failure."""
    from .. import skill_hub
    q = str(query.get("q", ""))[:120]
    try:
        hits = skill_hub.search(q, limit=10)
    except Exception as e:                      # noqa: BLE001 - offline is normal
        _json(h, 200, {"hits": [], "note": f"couldn't search the skill sources: "
                                           f"{type(e).__name__}"})
        return
    _json(h, 200, {"hits": [x for x in hits if "name" in x],
                   "notes": [f"{x.get('repo', '')}: {x.get('error', '')}"
                             for x in hits if "name" not in x]
                   + ([f"No public skill matches “{q}”. Try another word."] if not hits else [])})


def skills_add(h, app, body) -> None:  # POST library/add {repo, folder}
    """add a public skill pack as UNTRUSTED: it loads only after
    review + adoption. The reply carries the licence words, never keys."""
    from .. import skill_hub
    repo = str(body.get("repo", "")).strip()
    folder = str(body.get("folder", "")).strip()
    if not repo or not folder:
        _json(h, 400, {"ok": False, "error": "need both repo and folder"})
        return
    registry = _eng(app) / "skills"
    try:
        out = skill_hub.add(repo, folder, registry)
    except Exception as e:                      # noqa: BLE001 - offline is normal
        _json(h, 200, {"ok": False, "error": f"adding failed: {type(e).__name__}"})
        return
    if not out.get("ok"):
        _json(h, 200, {"ok": False, "error": out.get("error", "not added")})
        return
    _json(h, 200, {"ok": True, "name": out.get("name", ""), "untrusted": True,
                   "licence": out.get("license", ""),
                   "scripts": out.get("scripts", []),
                   "note": "Read it, then press Trust to use it."})


def skills_verify(h, app, body) -> None:  # POST library/verify {name}
    """verify a pack's signature with the engine's own verifier.
    The reply never carries key material: only the verdict and its words."""
    from ..tools.packsign import verify_pack
    name = str(body.get("name", ""))
    pack_dir = _eng(app) / "skills" / name
    if not name or not (pack_dir / "manifest.json").exists():
        _json(h, 404, {"ok": False, "error": f"no such pack: {name}"})
        return
    out = verify_pack(pack_dir)
    reply = {"ok": bool(out.get("ok")),
             "files": out.get("files", 0)}
    if out.get("ok"):
        reply["publisher"] = out.get("publisher", "")
        reply["note"] = "signature verifies over every file in the pack"
    else:
        reply["reason"] = out.get("reason", "verification failed")
    _json(h, 200, reply)


# --- MCP connected apps ----------------------------------------------------

def _cfg_path(app, project: bool = False) -> Path:
    from ..mcp_registry import config_file
    return config_file(_eng(app), project=project)


def _mcp_servers(app) -> dict:
    """Merged profile/project configuration, with project taking precedence."""
    from ..mcp_registry import listing
    configured = {}
    for project in (False, True):
        for name, spec in listing(_cfg_path(app, project=project)).items():
            configured[name] = (spec or {}, project)
    return configured


_TRIED: dict[str, dict] = {}       # The last real check of an app: {ok, tools, error}


def _no_sign_in(name: str, spec: dict) -> bool:
    """An app that has no sign-in of its own: it runs here, or needs no account."""
    from ..mcp_registry import POPULAR
    return (not spec.get("url") or bool(spec.get("token"))
            or POPULAR.get(name, {}).get("account") == "none")


_RUNNERS = {"npx": "Node.js", "uvx": "uv", "docker": "Docker"}


def _app_words(why: str) -> str:
    """Why an app doesn't work, in one plain line."""
    if "HTTP 401" in why or "HTTP 403" in why:
        return "it refused Aura: sign in, or check its key"
    if "cannot spawn" in why:
        return "its program couldn't be started on this computer"
    return why.split(": ", 1)[-1][:200] if why.startswith("mcp '") else why[:200]


def _mcp_state(name: str, spec: dict) -> dict:
    """What is really known about an app: off · a key is missing · works, with
    its tools · doesn't work, and why · not started yet."""
    from .. import mcp_tools
    from ..keystore import locked
    from ..mcp_client import load_servers_from_config, missing_keys
    from ..mcp_registry import is_on, runner_missing
    if not is_on(spec):
        return {"state": "off", "tools": 0}
    missing = missing_keys(spec)
    if missing:
        return {"state": "locked" if locked() else "needs-key", "tools": 0, "keys": missing}
    gone = runner_missing(spec)
    if gone:
        return {"state": "failed", "tools": 0,
                "problem": f"it needs {_RUNNERS.get(gone, gone)}, which isn't on this computer"}
    made = load_servers_from_config({"mcp_servers": {name: spec}})
    if not made:
        return {"state": "failed", "tools": 0, "problem": "its setup is incomplete: remove it and add it again"}
    key = mcp_tools._key(made[0])
    live = mcp_tools._LIVE.get(key)
    tried = _TRIED.get(key)
    if live is not None and getattr(live, "tools", None) and not getattr(live, "problem", ""):
        return {"state": "works", "tools": len(live.tools)}
    if tried:
        return ({"state": "works", "tools": tried["tools"]} if tried["ok"]
                else {"state": "failed", "tools": 0, "problem": tried["error"]})
    if live is not None and getattr(live, "problem", ""):
        return {"state": "failed", "tools": 0, "problem": _app_words(live.problem)}
    return {"state": "new", "tools": 0}


def mcp_list(h, app, query) -> None:  # GET library/mcp
    from ..mcp_registry import POPULAR, is_on
    from ..mcp_oauth import token_for
    rows = []
    for name, (spec, project) in sorted(_mcp_servers(app).items()):
        signed_in = None                       # It has no sign-in
        if not _no_sign_in(name, spec):
            try:
                signed_in = token_for(spec["url"]) is not None
            except Exception:                  # noqa: BLE001 - unavailable token store
                signed_in = False
        rows.append({"name": name, "title": _title(name), "on": is_on(spec),
                     "signed_in": signed_in, "project": project,
                     "runs": spec.get("url") or " ".join(
                         [str(spec.get("command", "")), *map(str, spec.get("args") or [])]),
                     **_mcp_state(name, spec)})
    _json(h, 200, {"added": rows,
                   "popular": [{"short": k, "name": v["name"], "by": v.get("by", ""),
                                "title": _title(k), "added": any(r["name"] == k for r in rows),
                                "what": v.get("what", ""), "account": v.get("account", "")}
                               for k, v in POPULAR.items()]})


def _title(name: str) -> str:
    from ..mcp_registry import POPULAR
    p = POPULAR.get(name)
    return (p.get("title") or p["by"]) if p else name


def mcp_check(h, app, body) -> None:  # POST library/mcp/check {name}
    """Start the app as a chat would, count its tools, stop it again."""
    from .. import mcp_tools
    from ..mcp_client import load_servers_from_config
    from ..setup_journeys import tools_of
    name = str(body.get("name", ""))
    selected = _mcp_servers(app).get(name)
    if selected is None:
        _json(h, 404, {"ok": False, "error": f"no app named {name!r}"})
        return
    spec = selected[0]
    now = _mcp_state(name, spec)
    if now["state"] not in ("off", "locked", "needs-key") and "its program" not in now.get("problem", ""):
        made = load_servers_from_config({"mcp_servers": {name: spec}})
        if made and not now.get("problem", "").startswith("it needs "):
            count, problem = tools_of(name, spec)
            _TRIED[mcp_tools._key(made[0])] = {
                "ok": not problem, "tools": count, "error": _app_words(problem or "")}
            now = _mcp_state(name, spec) if not problem else {
                "state": "failed", "tools": 0, "problem": _app_words(problem)}
    _json(h, 200, {"ok": True, "name": name, **now})


def mcp_switch(h, app, body) -> None:  # POST library/mcp/switch {name, on}
    from ..mcp_registry import DamagedFile, switch
    name = str(body.get("name", ""))
    on = bool(body.get("on", True))
    selected = _mcp_servers(app).get(name)
    try:
        ok = selected is not None and switch(name, on, _cfg_path(app, project=selected[1]))
    except DamagedFile as error:
        _json(h, 200, {"ok": False, "error": str(error)})
        return
    _json(h, 200 if ok else 404, {"ok": ok, **({} if ok else {"error": f"no app named {name!r}"})})


def mcp_key(h, app, body) -> None:  # POST library/mcp/key {name, key, value}
    """Save a key an app asks for. It goes to the key store, never to a file."""
    from .. import keystore
    from ..mcp_client import missing_keys
    name, key = str(body.get("name", "")), str(body.get("key", ""))
    selected = _mcp_servers(app).get(name)
    if selected is None or key not in missing_keys(selected[0]):
        _json(h, 404, {"ok": False, "error": "that app isn't waiting for this key"})
        return
    why = _save_app_key(keystore, key, body.get("value"))
    _json(h, 200, {"ok": not why, **({"error": why} if why else {})})


def _save_app_key(keystore, key: str, value) -> str:
    """Why it wasn't saved, or ''. The value never rides an answer."""
    value = str(value or "").strip()
    if key.startswith("MCP_") and value.lower().startswith("bearer "):
        value = value[7:].strip()              # Aura adds the word itself
    if not value:
        return "type or paste the key first"
    if keystore.locked():
        return "your keys are locked: open them in Settings, then try again"
    try:
        return "" if keystore.put(key, value) else "the key could not be stored"
    except Exception:                          # noqa: BLE001 - never return the raw error
        return "the key could not be stored"


def mcp_sign_in(h, app, body) -> None:  # POST mcp/sign-in {name}
    """Start the user's real OAuth/PKCE flow for a configured remote server."""
    selected = _mcp_servers(app).get(str(body.get("name", "")))
    if selected is None or not selected[0].get("url"):
        _json(h, 404, {"ok": False, "opened": False,
                       "error": "no configured remote server by that name"})
        return
    import webbrowser
    from .. import mcp_oauth
    opened = [False]

    def open_sign_in(url):
        opened[0] = bool(webbrowser.open(url))
        return opened[0]

    try:
        # Do not print or return the one-time authorization URL/code.
        mcp_oauth.login(selected[0]["url"], open_browser=open_sign_in,
                        say=lambda _message: None, paste=None)
    except Exception as error:                 # noqa: BLE001 - OAuth has several I/O failures
        _json(h, 200, {"ok": False, "opened": opened[0],
                       "error": f"sign-in failed ({type(error).__name__}); no token was accepted"})
        return
    _json(h, 200, {"ok": True, "opened": opened[0]})


def mcp_search(h, app, body) -> None:  # POST library/mcp/search {words}
    from ..mcp_registry import search
    words = str(body.get("words", ""))[:200]
    try:
        rows = search(words)
    except Exception:                         # noqa: BLE001 - offline registry is normal
        _json(h, 200, {"servers": [], "note": "The app list can't be reached. It may be down, "
                                              "or this computer is offline."})
        return
    _json(h, 200, {"servers": [{k: r.get(k) for k in ("name", "title", "description", "version", "needs")}
                               for r in rows]})


_SHOWN: dict[str, dict] = {}       # What a person was last shown for a name; that is what gets added


def _app_plan(hit: dict, local: str, keys: dict) -> tuple[dict | None, list[dict], str]:
    """(entry to save, the keys to ask for, why it can't be added)."""
    from .. import keystore
    from ..mcp_client import _expand_env
    from ..mcp_registry import key_name, spec_for
    chosen = [n for n in hit.get("may") or [] if keys.get(key_name(n))]
    spec = spec_for(hit["entry"], [*chosen, *(n for n in hit["needs"] if n not in chosen)]) \
        if hit.get("entry") else hit.get("spec")
    if not spec:
        return None, [], "Aura has no way to start this app"
    asks = []
    if spec.get("url"):
        for n in hit["needs"]:
            if n.lower() != "authorization":
                return None, [], f"it needs “{n}”, which Aura can't send yet"
            var = "MCP_" + "".join(c if c.isalnum() else "_" for c in local.upper()) + "_TOKEN"
            spec = {**spec, "token": "${" + var + "}"}
            asks.append({"name": var, "label": "Access key", "needed": True})
    else:
        asks = [{"name": key_name(n), "label": n, "needed": True} for n in hit["needs"]] + \
               [{"name": key_name(n), "label": n, "needed": False} for n in hit.get("may") or []]
    unlocked = not keystore.locked()
    for a in asks:
        a["saved"] = unlocked and bool(_expand_env("${" + a["name"] + "}"))
    return spec, asks, ""


def mcp_add(h, app, body) -> None:  # POST library/mcp/add {name} — the preview rides the reply
    """Show what an app runs and needs; on `confirm`, save its keys and add it.
    The entry is the registry's own, exactly as `/mcp add` in the terminal."""
    from .. import keystore
    from ..mcp_registry import POPULAR, DamagedFile, add, exact, runner_missing, short_name
    from ..setup_journeys import APP_TOKENS
    name = str(body.get("name", ""))
    short = next((k for k, v in POPULAR.items()
                  if name.lower() in (k, v["name"].lower())), "")
    hit = _SHOWN.get(name) if body.get("confirm") else None
    if hit is None:
        try:
            hit = exact(name)
        except Exception:                     # noqa: BLE001 - offline
            _json(h, 200, {"ok": False, "error": "The app list can't be reached. It may be down, or "
                                                 "this computer is offline."})
            return
    if hit is None:
        _json(h, 404, {"ok": False, "error": f"no registry entry: {name}"})
        return
    _SHOWN[name] = hit
    local = short or short_name(hit["name"])
    keys = {str(k): str(v) for k, v in (body.get("keys") or {}).items() if str(v).strip()}
    spec, asks, why = _app_plan(hit, local, keys)
    if spec is None:
        _json(h, 200, {"ok": False, "error": f"{hit.get('title') or local} can't be added: {why}"})
        return
    pop = POPULAR.get(short, {})
    guide = APP_TOKENS.get(short)
    missing = runner_missing(spec)
    preview = {
        "name": hit["name"], "local": local, "version": hit.get("version", ""),
        "title": _title(short) if short else (hit.get("title") or local),
        "by": pop.get("by", ""),
        "what": pop.get("what", "") or hit.get("description", ""),
        "command": spec.get("command", ""), "args": spec.get("args", []),
        "url": spec.get("url", ""),
        "env_names": [a["name"] for a in asks], "keys": asks,
        "guide": {"what": guide.what, "url": guide.url, "steps": list(guide.steps)} if guide else None,
        "sign_in": bool(spec.get("url")) and "sign-in" in pop.get("account", ""),
        "runner_missing": missing, "runner_name": _RUNNERS.get(missing or "", missing),
    }
    if not body.get("confirm"):
        _json(h, 200, {"ok": False, "preview": preview})   # The card decides
        return
    if local in _mcp_servers(app):
        _json(h, 200, {"ok": False, "error": f"you already have an app called {local}. Remove it first."})
        return
    names = {a["name"] for a in asks}
    lacking = [a["label"] for a in asks if a["needed"] and not a["saved"] and not keys.get(a["name"])]
    if lacking:
        _json(h, 200, {"ok": False, "error": f"it needs {', '.join(lacking)} first"})
        return
    try:
        path = _cfg_path(app, project=bool(body.get("project", False)))
        for key, value in keys.items():
            if key in names and (bad := _save_app_key(keystore, key, value)):
                _json(h, 200, {"ok": False, "error": bad})
                return
        add(local, spec, path)
    except DamagedFile as error:
        _json(h, 200, {"ok": False, "error": str(error)})
        return
    _SHOWN.pop(name, None)
    _json(h, 200, {"ok": True, "added": local, "preview": preview})


def mcp_remove(h, app, body) -> None:  # POST library/mcp/remove {name}
    from ..mcp_registry import DamagedFile, remove
    name = str(body.get("name", ""))
    selected = _mcp_servers(app).get(name)
    try:
        ok = (remove(name, _cfg_path(app, project=selected[1]))
              if selected is not None else False)
    except DamagedFile as error:
        _json(h, 200, {"ok": False, "error": str(error)})
        return
    _json(h, 200, {"ok": ok})


# --- keys -----------------------------------------------------------

_KEY_PREFIX = "sign-key:"     # The keystore name of a signing key's PRIVATE half


def keys_list(h, app, query) -> None:  # GET library/keys
    """the signing keys' NAMES only. Values never leave the store;
    the public half may ride (it is meant to be shared)."""
    from .. import keystore
    from ..tools.packsign import trusted_publishers
    pubs = {m.get("name", ""): k for k, m in trusted_publishers().items()}
    rows = []
    for n in keystore.names():
        if not n.startswith(_KEY_PREFIX):
            continue
        name = n[len(_KEY_PREFIX):]
        pub = pubs.get(name, "")
        rows.append({"name": name, "pub": pub[:16]})
    _json(h, 200, {"keys": rows, "stored_in": keystore.describe(),
                   "trusted": len(pubs)})


def keys_make(h, app, body) -> None:  # POST library/keys/make {name}
    """a fresh Ed25519 keypair generated INTO the OS keychain (via
    keystore), and the public half registered as a trusted publisher so packs
    signed with it verify. The reply carries the public half only."""
    from .. import keystore
    from ..tools.packsign import generate_keypair, trust_publisher
    name = str(body.get("name", "")).strip()
    if not name:
        _json(h, 400, {"ok": False, "error": "no key name"})
        return
    try:
        priv, pub = generate_keypair()
    except ImportError:
        _json(h, 200, {"ok": False,
                       "error": "pynacl is not installed — pip install pynacl"})
        return
    if not keystore.put(_KEY_PREFIX + name, priv.hex()):
        _json(h, 200, {"ok": False,
                       "error": f"could not store the key in {keystore.describe()}"})
        return
    trusted = trust_publisher(pub, name)
    if not trusted.get("ok"):
        _json(h, 200, {"ok": False, "error": trusted.get("error", "not registered")})
        return
    _json(h, 200, {"ok": True, "name": name, "public_key": pub,
                   "stored_in": keystore.describe()})


def keys_sign(h, app, body) -> None:  # POST library/keys/sign {name, pack}
    """sign a pack with YOUR key, read from the keystore at signing
    time. The private half never leaves the store and never rides a reply."""
    from .. import keystore
    from ..skills_registry import sign
    name = str(body.get("name", "")).strip()
    pack = str(body.get("pack", "")).strip()
    pack_dir = _canonical_pack_entry(_eng(app) / "skills", pack)
    if pack_dir is None or not pack_dir.is_dir():
        _json(h, 404, {"ok": False, "error": f"no such pack: {pack}"})
        return
    priv = keystore.get(_KEY_PREFIX + name)
    if not priv:
        _json(h, 404, {"ok": False,
                       "error": f"no signing key named {name} — make one first"})
        return
    try:
        out = sign(pack_dir, bytes.fromhex(priv))
    except Exception as e:                     # noqa: BLE001 - say why it failed
        _json(h, 200, {"ok": False, "error": f"signing failed: {type(e).__name__}"})
        return
    _json(h, 200, {"ok": True, "pack": pack, "signed_with": name,
                   "manifest": out.name})


# --- tool groups ----------------------------------------------------------

def _tool_about(fn: dict) -> str:
    """First 2 lines of the tool's description (the registry's own words)."""
    desc = str(fn.get("description", ""))
    lines = [ln.strip() for ln in desc.splitlines() if ln.strip()]
    if len(lines) < 2:
        lines = [s.strip() for s in desc.split(". ") if s.strip()][:2]
    return " ".join(lines)[:160]


def _tool_cost(fn: dict) -> str:
    """The registry's cost note when it carries one; local tools are free."""
    for k in ("cost", "x-cost"):
        if fn.get(k):
            return str(fn[k])
    return "free — local tool"


def _tool_row(name: str, tl) -> dict:  # Per-tool depth
    from ..tool_schemas import SCHEMAS
    fn = SCHEMAS.get(name, {}).get("function", {})
    return {"name": name,
            "about": _tool_about(fn) or name.replace("_", " "),
            "cost": _tool_cost(fn),
            "sent": tl.is_sent(name), "parked": name in tl.parked}


def _requested_tool_chat(h) -> str:
    """Desktop binds chat-owned controls with a header; old callers stay unscoped."""
    headers = getattr(h, "headers", {}) or {}
    return str(headers.get("X-Aura-Chat-ID", "")).strip()


def _runtime_for_chat(app, chat_id: str):
    """."""
    get = getattr(app.runtimes, "get", None)
    if get is not None:
        return get(chat_id)
    return (app.runtimes.by_id or {}).get(chat_id)


def _tools_payload(tl, editable: bool, chat_id: str = "", note: str = "") -> dict:
    groups: dict[str, list[str]] = {}
    for n in tl.all:
        from ..toolsets import set_of
        groups.setdefault(set_of(n), []).append(n)
    rows = []
    for g, names in sorted(groups.items()):
        rows.append({"group": g, "count": len(names),
                     "sent": any(tl.is_sent(n) for n in names),
                     "always": g == "core",
                     "parked": g in tl.parked,
                     "tools": [_tool_row(n, tl) for n in sorted(names)]})
    out = {"groups": rows, "editable": editable}
    from ..options import get as option_get
    out["park"] = bool(option_get("tools.park"))
    if chat_id:
        out["chat_id"] = chat_id
    if note:
        out["note"] = note
    return out


def _registry_tool_list():
    from ..tool_schemas import SCHEMAS
    from ..toolsets import ToolList
    return ToolList(list(SCHEMAS.values()))


def tools_list(h, app, query) -> None:  # GET library/tools
    chat_id = _requested_tool_chat(h)
    if chat_id:
        rt = _runtime_for_chat(app, chat_id)
        if rt is None:
            from pathlib import Path

            from .. import session_store
            path, _ = session_store.resolve(Path(app.runtimes.eng), chat_id,
                                            everywhere=False, persist_cache=False)
            if path is None:
                _json(h, 404, {"ok": False, "groups": [], "editable": False,
                               "chat_id": chat_id,
                               "error": f"no active runtime for selected chat: {chat_id}"})
                return
            _json(h, 200, _tools_payload(
                _registry_tool_list(), False, chat_id,
                "This chat isn't open yet. Send a message in it to change its tools."))
            return
        tl = getattr(rt.loop, "tool_list", None)
        if tl is None:
            _json(h, 200, _tools_payload(
                _registry_tool_list(), False, chat_id,
                "The selected chat has no editable tool list; showing the shared registry read-only."))
            return
        _json(h, 200, _tools_payload(tl, True, chat_id))
        return

    tl = None
    for rt in (app.runtimes.by_id or {}).values():
        tl = getattr(rt.loop, "tool_list", None)
        if tl is not None:
            break
    editable = tl is not None
    if tl is None:
        # Library is available before the first lazy chat exists. Read the same
        # registry/ToolList semantics without creating a runtime or a chat file.
        tl = _registry_tool_list()
    _json(h, 200, _tools_payload(tl, editable))


def tools_toggle(h, app, body) -> None:  # POST library/tools {group, on}
    on = bool(body.get("on", True))
    group = str(body.get("group", ""))
    chat_id = _requested_tool_chat(h)
    targets = []
    if chat_id:
        rt = _runtime_for_chat(app, chat_id)
        if rt is None:
            _json(h, 404, {"ok": False, "chat_id": chat_id,
                           "error": f"no active runtime for selected chat: {chat_id}"})
            return
        tl = getattr(rt.loop, "tool_list", None)
        if tl is None:
            raise Refused("selected chat has no editable tool list")
        targets = [tl]
    else:
        # Compatibility for the original unscoped public operation. Desktop
        # always sends the selected chat header and therefore never fans out.
        targets = [tl for rt in (app.runtimes.by_id or {}).values()
                   if (tl := getattr(rt.loop, "tool_list", None)) is not None]
    if not targets:
        raise Refused("open a chat to change tool groups")
    from ..toolsets import set_of, tools_command
    if group == "core":
        raise Refused("Aura needs its core tools, so they stay on")
    if not any(set_of(n) == group for tl in targets for n in tl.all):
        _json(h, 404, {"ok": False, "error": f"no tool group named {group!r}"})
        return
    for tl in targets:
        tools_command(tl, ["on" if on else "off", group])     # As tools on|off does
    _json(h, 200, {"ok": True, **({"chat_id": chat_id} if chat_id else {})})


def tools_park(h, app, body) -> None:  # POST library/tools/park {tool, park}
    """put ONE tool away now; the rest of its group stays as it is.
    Asking for it (here, or the model by name) brings it back."""
    from ..toolsets import CORE
    tool = str(body.get("tool", ""))
    park = bool(body.get("park", True))
    chat_id = _requested_tool_chat(h)
    if chat_id:
        rt = _runtime_for_chat(app, chat_id)
        if rt is None:
            _json(h, 404, {"ok": False, "chat_id": chat_id,
                           "error": f"no active runtime for selected chat: {chat_id}"})
            return
        targets = [getattr(rt.loop, "tool_list", None)]
    else:
        targets = [getattr(rt.loop, "tool_list", None)
                   for rt in (app.runtimes.by_id or {}).values()]
    if park and tool in CORE:
        raise Refused("Aura needs its core tools, so they stay on")
    seen = False
    for tl in targets:
        if tl is None or tool not in tl.all:
            continue
        seen = True
        if park:
            tl.sent = [n for n in tl.sent if n != tool]
            tl.waiting = [n for n in tl.waiting if n != tool]
            tl.parked.add(tool)
        else:
            tl.add_tool(tool, "switched on in the Library")
    if not seen:
        _json(h, 404, {"ok": False, "error": f"no such tool: {tool}"})
        return
    _json(h, 200, {"ok": True, "tool": tool, "parked": park,
                   **({"chat_id": chat_id} if chat_id else {})})


# --- custom commands + hooks -----------------------------------------------

def commands_list(h, app, query) -> None:  # GET library/commands
    from ..custom_commands import discover
    cmds = discover(_eng(app))
    _json(h, 200, {"commands": [{"name": n, "what": c.description, "file": str(c.path or "")}
                                for n, c in sorted(cmds.items())]})


def commands_open(h, app, body) -> None:  # POST library/commands/open
    """Open a command selected from discover(), never an arbitrary supplied path."""
    from ..custom_commands import discover
    cmd = discover(_eng(app)).get(str(body.get("name", "")))
    if cmd is None or cmd.path is None:
        _json(h, 404, {"ok": False, "error": "no such custom command"})
        return
    path = cmd.path.resolve()
    from ..open_file import open_file
    why = open_file(path)
    if why:
        _json(h, 200, {"ok": False, "opened": False, "error": f"could not open the command file: {why}"})
        return
    _json(h, 200, {"ok": True, "opened": True})


def _hooks_state_path(app) -> Path:  # The shared execution switch store
    from ..cronops import hooks_state_path
    return hooks_state_path(_eng(app), getattr(app, "workspace", None))


def _hooks_state(app) -> dict:
    from ..cronops import hooks_state
    return hooks_state(_eng(app), getattr(app, "workspace", None))


def hooks_list(h, app, query) -> None:  # GET library/hooks
    from ..cronops import HOOK_EVENTS, hook_scripts
    eng = _eng(app)
    state = _hooks_state(app)               # 8.3.9: persisted on/off per event
    rows = []
    for ev in HOOK_EVENTS:
        scripts = [p.name for p in hook_scripts(eng, ev)]
        rows.append({"event": ev, "scripts": scripts,
                     "on": bool(state.get(ev, True))})
    _json(h, 200, {"hooks": rows})


def hooks_toggle(h, app, body) -> None:  # POST library/hooks/toggle {name, on}
    from ..cronops import HOOK_EVENTS, set_hook_enabled
    name = str(body.get("name", ""))
    if name not in HOOK_EVENTS:
        _json(h, 400, {"ok": False, "error": f"no such hook event: {name}"})
        return
    on = bool(body.get("on", True))
    set_hook_enabled(_eng(app), name, on, getattr(app, "workspace", None))
    _json(h, 200, {"ok": True, "event": name, "on": on})
