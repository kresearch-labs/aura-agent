"""Mediator: the deterministic Trusted Computing Base.

Every tool call, without exception, passes through execute. There is no bypass
path. The LLM proposes; the mediator disposes (BLUEPRINT Part 2.1).

Design laws enforced here:
  1. Scope is a deterministic predicate evaluated OUTSIDE the LLM, every call.
  2. Budgets are hard ceilings, not suggestions.
  3. Every call appends an audit line before the result is returned —
     refusals included. Silence is a bug.

Zero LLM involvement. Zero network calls. Fully property-testable.
"""
from __future__ import annotations

import hashlib
import json
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import Enum
import re
from pathlib import Path
from typing import Any, Callable
from .eventlog import log_swallowed

# The mediator whose tool is running now (each chat has its own)
_KEYS_FILE = "keys_allowed.json"      # Names only, never a value


def _saved_keys(root: Path) -> list[str]:
    try:
        got = json.loads((Path(root) / _KEYS_FILE).read_text(encoding="utf-8"))
        return [k for k in got if isinstance(k, str)]
    except (OSError, ValueError, TypeError):
        return []


def _save_key(root: Path, name: str) -> None:
    (Path(root) / _KEYS_FILE).write_text(
        json.dumps(sorted({*_saved_keys(root), name})), encoding="utf-8")


RUNNING: ContextVar[Any] = ContextVar("aura_running_mediator", default=None)


class Violation(Exception):
    """A refused call. Refusal is audit-logged, never silent."""


class BlastRadius(Enum):
    READ = "read"        # Cannot change target or engagement state
    WRITE = "write"      # Changes files inside engagement root
    EXECUTE = "execute"  # Runs commands / touches the network


@dataclass(frozen=True)
class ToolSpec:
    """Static, code-authored metadata. The LLM never supplies these."""
    name: str
    blast_radius: BlastRadius
    # extract_target(args) -> host/ip/domain the call will touch, or None
    extract_target: Callable[[dict], str | None]
    default_timeout: float = 300.0
    # Ask the operator before EVERY call, at every assist level (L3 too), and
    # never offer "always" — e.g. changing the operator's rules
    always_ask: bool = False
    # describe(args) -> one extra line for the approval card (e.g. the text
    # of the rule a remove-by-number would delete)
    describe: Callable[[dict], str] | None = None
    # ask_when(args) -> reason to ask the operator for THIS call, or None to
    # let it through (e.g. memory text that reads like orders). Like
    # always_ask, it applies at every level and is never pre-approved.
    ask_when: Callable[[dict], str | None] | None = None


@dataclass
class Budgets:
    per_call_timeout: float = 300.0
    session_tool_caps: dict[str, int] = field(default_factory=dict)
    # Was a hard-coded 4M that nothing enforced. Now opt-in (the design law is
    # 'uncapped by default'); set via budget, saved settings or
    # AURA_TOKEN_CEILING. Passing it WARNS once — the loop never stops working
    # work for it (SETTINGS_DESIGN ruling).
    token_ceiling: int | None = None
    tokens_spent: int = 0
    warned_at: int | None = None          # Ceiling value already warned for
    _tool_counts: dict[str, int] = field(default_factory=dict)

    def check_and_count(self, spec: ToolSpec) -> None:
        n = self._tool_counts.get(spec.name, 0) + 1
        cap = self.session_tool_caps.get(spec.name)
        if cap is not None and n > cap:
            raise Violation(f"budget: tool '{spec.name}' exceeded session cap {cap}")
        self._tool_counts[spec.name] = n

    def add_tokens(self, n: int) -> bool:
        """Count tokens; False once a ceiling is set and crossed."""
        self.tokens_spent += max(0, int(n or 0))
        return not self.over_ceiling()

    def over_ceiling(self) -> bool:
        return bool(self.token_ceiling) and self.tokens_spent >= self.token_ceiling


class Scope:
    """Deterministic target membership. scope.json data is the ONLY source."""

    def __init__(self, hosts: set[str], cidrs: list[str], domains: set[str],
                 web_all: bool = False, web_all_set: bool = False):
        self.hosts = {h.lower() for h in hosts}
        self.cidrs = list(cidrs)
        self.domains = {d.lower() for d in domains}
        self.web_all = bool(web_all)
        self.web_all_set = bool(web_all_set)

    @classmethod
    def from_dict(cls, d: dict) -> Scope:
        return cls(
            hosts=set(d.get("hosts", [])),
            cidrs=list(d.get("cidrs", [])),
            domains=set(d.get("domains", [])),
            web_all=bool(d.get("web_all", True)),
            web_all_set=bool(d.get("web_all")),
        )

    def allows(self, tool: str, target: str | None) -> bool:
        """contains(), plus the all-websites switch for web readers."""
        if self.contains(target):
            return True
        from .tool_names import WEB_READERS
        return self.web_all and tool in WEB_READERS and is_public_host(target or "")

    def contains(self, target: str | None) -> bool:
        """Pure predicate. No DNS here — the RESOLVED value must be in scope."""
        if target is None:
            return True  # Call touches nothing network-reachable
        t = target.strip().lower()
        if not t:
            return True
        if t in self.hosts:
            return True
        if t in self.domains or any(t.endswith("." + d) for d in self.domains):
            return True
        return any(self._ip_in(c, t) for c in self.cidrs)

    @staticmethod
    def _ip_in(cidr: str, ip: str) -> bool:
        try:
            import ipaddress

            return ipaddress.ip_address(ip) in ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            return False


_URL_RX = __import__("re").compile(r"\bhttps?://([^/\s:'\"`?#]+)", __import__("re").I)


def _url_hosts(cmd: str) -> list[str]:
    """The hosts of the web addresses written in a command."""
    out: list[str] = []
    for h in _URL_RX.findall(cmd or ""):
        h = h.lower().split("@")[-1]
        if h and h not in out:
            out.append(h)
    return out


def is_public_host(host: str) -> bool:
    """A name or address on the public internet: not localhost, not a
    private / loopback / link-local address, not a one-word or .local /
    .internal / .lan name."""
    import ipaddress
    h = host.strip().lower().rstrip(".")
    if not h or h == "localhost" or h.endswith((".localhost", ".local", ".internal",
                                                ".lan", ".home", ".corp", ".intranet")):
        return False
    try:
        ip = ipaddress.ip_address(h.strip("[]"))
        return ip.is_global
    except ValueError:
        pass
    return "." in h


class Mediator:
    """execute() is the only door. ~300 LOC by design; grow tests, not code."""

    def __init__(self, scope: Scope, budgets: Budgets, audit_path: Path,
                 engagement_root: Path):
        self.scope = scope
        self.budgets = budgets
        self.audit_path = audit_path
        self.root = engagement_root.resolve()
        self.tools: dict[str, ToolSpec] = {}
        self.mode = "act"          # 'plan' restricts to plan-safe tools
        self.no_way_back = ""      # Why this call's files could not come back ("" = they can)
        self.assist = "L2"         # L1 every write · L2 risky (G3) only · L3 never
        self.grade_overrides: dict[str, str] = {}   # e.g. MCP hints
        # Set by an interactive surface (chat, `aura run` on a TTY):
        # approver(request) -> "once" | "always" | "deny". None = nobody to
        # ask, so a gated call is refused (headless, cron, piped input).
        self.approver: Callable[[dict], str] | None = None
        # asker(question, options) -> chosen option text | None: a
        # question for the user that isn't an approval (e.g. which free
        # search services may be used). None = nobody to ask.
        self.asker: Callable[[str, list[str]], str | None] | None = None
        self._declined: set[tuple[str, str]] = set()  # (tool, args digest)
        # Skill packs loaded in this conversation, with the limits their
        # manifests declare; saved next to the session (the loop points
        # pack_record at it). Every call must fit every active pack.
        self.pack_limits: dict = {}
        self.pack_record: Path | None = None
        # 2.9: workspace whose hooks/ (and the profile's hooks) fire on tool_start
        # / tool_done; None = hooks off (helpers, tests)
        self.hooks_root: Path | None = None
        self.plan_safe: set[str] = set()
        self.killed = False        # .kill observed by REPL flips this
        # Operator constraints root (engagement dir). Set by callers whose
        # work_dir differs (arena sandboxes); default = engagement root
        self.constraints_root: Path | None = engagement_root.resolve()
        # outside.py: folders outside the project the file tools may use —
        # saved for the project, plus the ones allowed in this chat
        from .outside import saved as _saved_dirs
        self.outside_ok: set = set(_saved_dirs(engagement_root))
        self.outside_exact: set = set()      # Exact paths (a file on a drive)
        self.chat_grants: set[str] = set()   # What a yes covers for the whole chat
        self.keys_ok: set[str] = set()       # Keys this chat's commands may use
        self._undo_once: list = []           # Takes back what covers the running call only
        self._picked = ""                    # The choice the user took last
        self.tried_in_box: set[str] = set()  # Blocked once: the next try asks to run outside
        self._cs: dict = {}                  # Mirror of the chat's recorded state
        self.chat_state_rec = None           # session.record_chat_state, when a chat runs
        # (folder ladder): notebook = the no-project home, where the FIRST
        # WRITE is what picks the work folder (the card suggests suggest_dir —
        # the folder the user named, else ~/Aura/<task>); allowed folders pile
        # up in outside_ok, the chat never moves.
        self.notebook = False
        self.suggest_dir: Path | None = None
        # Sandbox knobs (the mirror of the sandbox switch; the agent never
        # writes these — the keys never live inside the box)
        self.sandbox_on = False
        self.sandbox_auto = False
        self.need_box = False        # The command being run must stay in a sandbox
        self._box_waived = False     # "Run everything normally" on the no-sandbox card
        self.shared_cache = True
        self.net_registries = True   # The registries floor

    def remember_chat_state(self, patch: dict) -> None:
        """Record chat-lived state (mode, allowances, nos) into the chat file
        when this mediator runs a chat that has one. Best-effort: a state
        write must never break the action that caused it."""
        rec = getattr(self, "chat_state_rec", None)
        if callable(rec):
            try:
                rec(patch)
            except Exception:                              # noqa: BLE001
                pass

    def _cs_add(self, key: str, value: str) -> None:
        """One chat-earned grant (a folder, a file, a site) into the state."""
        items = set(self._cs.get(key) or [])
        items.add(value)
        self._cs[key] = sorted(items)
        self.remember_chat_state({key: self._cs[key]})

    def register(self, spec: ToolSpec, plan_safe: bool = False) -> None:
        self.tools[spec.name] = spec
        if plan_safe:
            self.plan_safe.add(spec.name)

    def _box_speaks(self, name: str, spec: "ToolSpec") -> bool:
        """Auto-allow — both flips ON and the call is one the box can contain: the
        boundary itself is the permission.
        """
        if not (self.sandbox_on and self.sandbox_auto):
            return False
        if spec.always_ask or getattr(self, "turn_readonly", False):
            return False
        if name not in ("run_command", "process_start"):
            return False
        from .sandbox import will_box
        return will_box()

    @staticmethod
    def _box_offer() -> str | None:
        """Where a sandbox can be had for a click: say so on the card."""
        import sys
        if sys.platform != "win32":
            return None
        try:
            from . import sandbox_win as SW
            if SW.offered() and SW.installed() is None:
                return ("with the sandbox, Aura wouldn't need to ask this: Safety > Set up the sand"
                        "box, or `aura setup safety`")
        except Exception:                              # noqa: BLE001
            pass
        return None

    def _want_box(self, name: str, args: dict) -> bool:
        """The user wants this command in a sandbox (said so, or the switch is
        on). With none here it isn't run on the quiet: they choose. True = they
        chose to run it normally."""
        from .sandbox import fenced
        self.need_box = False
        asked = str((args or {}).get("sandbox", "")).lower() in ("1", "true", "yes")
        if not (asked or self.sandbox_on) or self._box_waived:
            return False
        if getattr(self, "outside_box_ok", False) and not asked:
            return False                     # They said: everything outside, for this chat
        if fenced():
            self.need_box = True
            return False
        import sys
        from . import ask_card as C
        from .sandbox_os import required, weaker_box
        can_get, strict = bool(self._box_offer()), required()
        fix = (f"Microsoft's sandbox for Windows is a small download ({self._box_size()} MB)." if can_get
               else weaker_box() if sys.platform.startswith("linux")
               else "Docker Desktop gives you one.")
        if self.approver is None:
            self._audit(name, args, "REFUSED_NO_SANDBOX", None)
            raise Violation("the user wants this in a sandbox, this computer has none, and nobody is here "
                            "to choose — it was not run. Say so")
        self._ask(name, self.tools[name], args, "G2", "a sandbox was asked for and there is none here",
                  allow_always=False, heading="no sandbox here", card=C.no_box(fix, can_get, strict))
        if self._picked == "box":
            self._after_yes()
            if not fenced():
                raise Violation("the sandbox was set up but doesn't work on this computer, so the command "
                                "was not run — tell the user, and ask whether to run it normally")
            self.need_box = True
            return False
        if self._picked == "chat":
            self._box_waived = True
            self.sandbox_on = False
            self._cs["sandbox_box"] = False
            self.remember_chat_state({"sandbox_box": False})
        return True

    @staticmethod
    def _box_size() -> int:
        from .sandbox_win import PACKAGE_SIZE
        return round(PACKAGE_SIZE / 1e6)

    def _after_yes(self) -> None:
        """What two of the choices do before the call runs."""
        if self._picked == "copy":
            from .checkpoints import create
            create(getattr(self, "work_dir", None) or self.root, label="before-delete", store=self.root)
        elif self._picked == "box":
            from . import sandbox_win as SW
            try:
                SW.get(say=lambda *_: None)
            except Exception as e:                     # noqa: BLE001
                raise Violation(f"the sandbox couldn't be set up ({e}), so the command was not run — "
                                "tell the user") from None

    def keys_allowed(self) -> set[str]:
        """The names of the keys commands may use: this chat's, and the project's."""
        return self.keys_ok | set(_saved_keys(self.root))

    def _ask_keys(self, name: str, args: dict) -> None:
        """A command that uses a key by its name: hidden unless the user says
        yes. A no isn't a refusal — it runs without the key."""
        from .look_inside import names_used
        from .sandbox import key_names
        work = getattr(self, "work_dir", None) or self.root
        cmd = str((args or {}).get("cmd") or "")
        try:
            ok = self.keys_allowed()
            wanted = [k for k in names_used(cmd, work, key_names())
                      if k not in ok and not k.upper().startswith("AURA_")]
        except Exception:                              # noqa: BLE001 - not known: stays hidden
            return
        for key in wanted:
            no = ("key", key)
            if no in self._declined:
                continue
            if self.assist == "L3":
                self.keys_ok.add(key)
                continue
            if self.approver is None:
                continue
            from . import ask_card as C
            from .approvals import ask_operator

            def _keep(key=key) -> str:
                _save_key(self.root, key)
                return f"commands in this project may use {key}"
            ok_, note = ask_operator(
                self.root, self.approver, name, dict(args or {}, key=key), "G2", key,
                f"the command uses {key}, a key saved on this computer — yes lets this chat's "
                "commands use it, always lets this project's. A no runs it without the key",
                heading=f"Let it use {key}?", on_always=_keep, card=C.key(key))
            if ok_:
                if getattr(note, "picked", "") == "once":
                    self._allow_once(self.keys_ok, key)
                else:
                    self.keys_ok.add(key)
                    self._cs_add("granted_keys", key)
                self._audit(name, args, f"OK_KEY:{key}", None)
            elif "declined" in note:
                self._declined.add(no)
                self.remember_chat_state({"declined": self.declined_serialized()})
                self._audit(name, args, f"NO_KEY:{key}", None)

    def _run_as(self, run: Callable[[dict], Any], args: dict) -> Any:
        """Run a tool with THIS chat's permissions (tools/fs.py _granted)."""
        token = RUNNING.set(self)
        try:
            return run(args)
        finally:
            RUNNING.reset(token)

    def execute(self, name: str, args: dict, run: Callable[[dict], Any]) -> Any:
        """One call through every check. What the user allowed "just this once"
        ends with it, whatever happens."""
        before, self._undo_once = self._undo_once, []
        try:
            return self._execute(name, args, run)
        finally:
            for undo in self._undo_once:
                undo()
            self._undo_once = before

    def _allow_once(self, where: set, what) -> None:
        if what not in where:
            where.add(what)
            self._undo_once.append(lambda: where.discard(what))

    def _execute(self, name: str, args: dict, run: Callable[[dict], Any]) -> Any:
        if self.killed:
            raise Violation("kill switch active (.kill present) — loop halted")
        spec = self.tools.get(name)
        if spec is None:
            raise Violation(f"unknown tool '{name}' — not registered, refused")
        # What else could be done, in the model's words: choices on the card, never
        # part of the call itself
        from .approvals import OTHER, OTHER_WAYS
        OTHER.set((args or {}).get(OTHER_WAYS))
        if isinstance(args, dict) and OTHER_WAYS in args:
            args = {k: v for k, v in args.items() if k != OTHER_WAYS}
        # Changing one of Aura's own settings always asks the user with a card,
        # so it stays possible in plan and discuss mode
        _own_setting = name == "settings_set"
        # Plan mode also runs commands that only look (ls, git status, cat ….
        _looks = False
        if self.mode == "plan" and name == "run_command":
            try:
                from .action_risk import only_reads
                _looks = only_reads(str((args or {}).get("cmd") or ""))
            except Exception:                        # noqa: BLE001
                _looks = False
        if self.mode == "plan" and name not in self.plan_safe and not _own_setting                 and not _looks:
            self._audit(name, args, "REFUSED_MODE", None)
            raise Violation(f"plan mode: '{name}' isn't available — the user asked for a plan "
                            "first. Read and look as much as you need, then write the plan as "
                            "numbered steps in your answer; the user starts the work from there")
        # Discuss: the user wants to talk, not to have the work done — reading
        # and searching to understand are fine, nothing that changes anything
        # (files, commands, plans) runs
        if self.mode == "discuss" and spec.blast_radius != BlastRadius.READ and not _own_setting:
            self._audit(name, args, "REFUSED_MODE", None)
            raise Violation(f"discuss mode: '{name}' would change something — the user only "
                            "wants to talk. Answer in words; if they want it done, say "
                            "/discuss off lets you do it")
        # Assist levels, as the assist menu describes them: L1 asks before
        # every write/execute (a saved grant can pre-approve) L2 asks only
        # before G3 — can't be undone or reaches outside L3 never asks (what L2
        # actually did before; explicit opt-in): an active skill pack's
        # declared limits — checked before any question, so the operator is
        # never asked about a call that the pack's limits would refuse anyway
        for _lim in list(self.pack_limits.values()):
            from .pack_limits import check as _pack_check
            _why = _pack_check(_lim, name, spec.blast_radius.value, args)
            if _why:
                self._audit(name, args, f"REFUSED_PACK:{_lim.name}", None)
                raise Violation(
                    f"skill pack '{_lim.name}' is active and did not declare "
                    f"this: {_why}. Its limits hold for the rest of this "
                    "conversation; tell the operator if the task needs more")
        # scope before any question: the operator is never asked to approve
        # a call that scope would refuse anyway
        target = spec.extract_target(args)
        # /web all off: public sites ask again
        _reading = name in ("web_crawl", "web_search") and \
            getattr(self.scope, "web_all", True) and is_public_host(str(target or ""))
        if not _reading and not self.scope.allows(name, target) and \
                str(target or "").lower() not in getattr(self, "scope_ok", set()):
            if not self._ask_scope(name, args, str(target)):
                self._audit(name, args, "REFUSED_SCOPE", target)
                raise Violation(
                    f"scope: '{target}' is not in this project's allowed list and the "
                    "user didn't allow it — don't retry it; continue another way")
        # 2.9: the operator's tool_start hooks — before any question, so the
        # operator is never asked about a call their own hook blocks
        _pre = self._hook("tool_start", name, args)
        if _pre.get("blocked"):
            self._audit(name, args, "REFUSED_HOOK", None)
            raise Violation(f"a hook blocked '{name}': "
                            f"{_pre.get('reason') or 'exit 2'}")
        # Some calls always need the operator — no level skips them
        approved = False
        # outside.py: a file tool reaching a folder outside the project asks
        # first (yes = that folder for this chat, always = saved for the
        # project); L3 never asks
        _out = self._outside(name, args)
        if _out is not None:
            folder, path = _out
            if self._only_reading(name, args) and (not getattr(self, "tainted", False) or self._own_plan(path)):
                approved = True                  # Looking changes nothing: no card
                self._allow_once(self.outside_exact, Path(path).resolve())      # The file tool checks too
            elif self.assist == "L3":
                self.outside_ok.add(folder)
            elif self._ask_outside(name, spec, args, folder, path):
                approved = True
            else:
                self._audit(name, args, "REFUSED_OUTSIDE", None)
                raise Violation(
                    f"'{path}' is outside the project and nobody is at the keyboard "
                    "to allow it — continue without it and say what you needed")
        ask_why = None
        if spec.always_ask:
            ask_why = "the agent proposes this; it can't be pre-approved"
        elif spec.ask_when is not None:
            try:
                ask_why = spec.ask_when(args)
            except Exception:
                ask_why = "this call could not be checked — asking to be safe"
        # Commands: asked by WHAT they do, not which site they name. Reading
        # and downloading for the work never ask; running outside code asks
        # once per task; sending things out asks every time. The command is
        # followed into the scripts it starts (look_inside.py); what can't be
        # read there is the sandbox's to stop, and asks where there is no box.
        self._grant_for_call = None
        _always, _hint, _card = False, None, None
        from . import ask_card as C
        self.need_box = False
        _normally = name in ("run_command", "process_start", "run_code") and \
            not getattr(self, "_by_user", False) and self._want_box(name, args)
        if not ask_why and name in ("run_command", "process_start") and \
                not getattr(self, "_by_user", False):
            _grants = getattr(self, "task_grants", None)
            if _grants is None:
                _grants = self.task_grants = set()
            _grants = _grants | self.chat_grants
            if str((args or {}).get("network", "")).lower() in ("1", "true", "yes") \
                    and "full-network" not in _grants:
                ask_why = ("the command asks for the full network, with no filter "
                           "(yes covers this chat)")
                self._grant_for_call = "full-network"
                _card = C.network()
            if not ask_why:
                from .look_inside import judge
                from .sandbox import fenced
                _cmd = str((args or {}).get("cmd") or "")
                try:
                    _kind, _what, _where = judge(
                        _cmd, getattr(self, "work_dir", None) or self.root, fenced(self))
                except Exception:                      # noqa: BLE001 - never a silent yes
                    _kind, _what, _where = "dark", "Aura couldn't look at what it does", ""
                _in = f", in {_where}" if _where else ""
                _once = f"run:{_where or _cmd}:{_what}"
                if _kind == "send":
                    ask_why = (f"it sends things out of this computer ({_what}{_in}) — "
                               "asked every time")
                    _always, _card = True, C.send(_what, _where)
                elif self.assist == "L3":
                    pass                               # Works on its own: only sending asks
                elif _kind == "gone":
                    ask_why = (f"it wipes something no saved copy brings back ({_what}{_in}) — "
                               "asked every time")
                    _always, _card = True, C.wipe(_what, _where)
                elif _kind == "reaches":
                    ask_why = f"it changes something outside this project ({_what}{_in})"
                    _card = C.reaches(_what, _where)
                elif _kind == "run_outside" and _what not in _grants:
                    ask_why = (f"it {_what}{_in} — outside code that runs on your computer "
                               "(yes covers this task)")
                    self._grant_for_call = _what
                    _card = C.outside_code(_what, _where)
                elif _kind == "computer" and f"close:{_what}" not in _grants:
                    ask_why = f"it closes {_what} on your computer{_in} (yes covers this chat)"
                    self._grant_for_call = f"close:{_what}"
                    _card = C.closes(_what)
                elif _kind == "dark" and _once not in _grants and not _normally:
                    ask_why = (f"{_where or 'this command'}: {_what}, so Aura can't tell beforehand "
                               "what it changes (yes covers it for this chat)")
                    self._grant_for_call = _once
                    _hint = self._box_offer()
                    _card = C.unseen(_what, _where, bool(_hint))
        # promptware gate: outside text in this task tried to give
        # instructions — commands ask first at every level, full autonomy too
        if not ask_why and getattr(self, "tainted", False):
            from .autonomy import _TAINT_GATED
            if name in _TAINT_GATED:
                ask_why = ("outside text in this task tried to give instructions — "
                           "check this is what you asked for")
        # a delete or overwrite that no saved copy can bring back (loop.py)
        if not ask_why and self.assist != "L3" and self.no_way_back:
            ask_why = self.no_way_back
            _card = C.delete(ask_why)
        if ask_why:
            if not self._ask(name, spec, args, None, ask_why,
                             allow_always=False, hint=_hint, card=_card,
                             heading=("needs your OK every time"
                                      if spec.always_ask or _always
                                      else "needs your OK")):
                self._audit(name, args, "REFUSED_ASSIST", None)
                raise Violation(
                    f"assist: '{name}' needs the operator's OK ({ask_why}) "
                    "and nobody is here to answer — suggest it to the "
                    "operator in your answer instead")
            approved = True
            self._after_yes()
            # "Just this once" on a card that also offers the whole chat covers
            # this call only
            _short = self._picked == "once" and any(
                x["id"] == "chat" for x in (_card or {}).get("choices", ()))
            if getattr(self, "_grant_for_call", None) and not _short:   # The yes covers this task
                self.task_grants.add(self._grant_for_call)
                if self._grant_for_call == "full-network" or \
                        self._grant_for_call.startswith(("run:", "close:")):
                    self.chat_grants = self.chat_grants | {self._grant_for_call}
                    self._cs_add("granted_runs", self._grant_for_call)
        self._grant_for_call = None
        if name in ("run_command", "process_start") and not getattr(self, "_by_user", False):
            self._ask_keys(name, args)
        if self.assist == "L2" and not approved:
            try:
                from .autonomy import grade_of as _g
                _is_g3 = _g(name, spec.blast_radius.value,
                            overrides=self.grade_overrides, args=args,
                            tainted=bool(getattr(self, "tainted", False))) == "G3"
            except Exception:
                _is_g3 = True        # Grading broke → ask rather than act
            if not _is_g3 and self._box_speaks(name, spec):
                self._audit(name, args, "OK_BOX:auto-allow", None)
                approved = True
            elif _is_g3 and self._ask(name, spec, args, "G3",
                                    "can't be undone or reaches outside",
                                    card=(C.reaches(str((args or {}).get("cmd") or "")[:80])
                                          if name in ("run_command", "process_start") else None)):
                _is_g3 = False                     # The operator said yes
            if _is_g3:
                self._audit(name, args, "REFUSED_ASSIST", None)
                raise Violation(
                    f"assist: '{name}' can't be undone or reaches outside "
                    "(G3) — needs operator approval (L2). Tell the operator "
                    "what you want to run; they can run it themselves or "
                    "allow it")
        if (self.assist == "L1" and not approved
                and spec.blast_radius in (BlastRadius.WRITE, BlastRadius.EXECUTE)):
            # BUILD 3: a persisted grant (action TYPE + TARGET, G3 never,
            # wildcard-execute banned) satisfies the L1 gate for this call —
            # audited as OK_GRANT:<id>, never silently
            _grant = None
            try:
                from .autonomy import grade_of, grant_target, match_grant
                # args matter: `git push` is G3 and must never match a grant
                _grade = grade_of(name, spec.blast_radius.value,
                                  overrides=self.grade_overrides, args=args,
                                  tainted=bool(getattr(self, "tainted", False)))
                _tgt = grant_target(name, args, spec)
                _grant = match_grant(self.root, _grade, name, str(_tgt))
            except Exception:
                _grant = None  # Grant machinery must never widen the gate
            if _grant is None and self._box_speaks(name, spec):
                self._audit(name, args, "OK_BOX:auto-allow", None)
                _grant = {"id": "box"}
            if _grant is None and self._ask(
                    name, spec, args, None, "strict mode asks before every "
                    "write or command"):
                _grant = {"id": "operator"}
            if _grant is None:
                self._audit(name, args, "REFUSED_ASSIST", None)
                raise Violation(
                    f"assist: '{name}' needs operator approval (L1) — nobody "
                    "is here to answer (chat asks; /approvals saves a permission)")
            if _grant.get("id") not in ("operator", "box"):
                self._audit(name, args, f"OK_GRANT:{_grant.get('id', '?')}",
                            None)
        self.budgets.check_and_count(spec)
        if spec.blast_radius != BlastRadius.READ:
            # anything that could change files (a write, a command): the
            # counter run_checks compares to skip an identical re-run
            self._changes = getattr(self, "_changes", 0) + 1
            if name in ("write_file", "edit_file", "multi_edit", "apply_patch",
                        "make_office_file") \
                    and isinstance(args.get("path"), str):
                # the files this run changed: run_checks picks their tests
                if not hasattr(self, "_changed_paths"):
                    self._changed_paths = []
                if args["path"] not in self._changed_paths:
                    self._changed_paths.append(args["path"])
        timeout = min(spec.default_timeout, self.budgets.per_call_timeout)
        t0 = time.monotonic()
        try:
            if name in ("web_search", "web_crawl") and getattr(self, "_research_left", None) is not None:
                if self._research_left <= 0:        # find_way: the research the user allowed
                    raise Violation("the research the user allowed is used up — go on with "
                                    "what you found, or tell the user plainly")
                self._research_left -= 1
            result = self._run_as(run, args)
            if name in ("run_command", "process_start") and isinstance(result, str):
                from .find_way import affordance    # The way out rides in the failure
                result = result + affordance(name, result)
        except Violation as e:
            # tool-internal refusal (e.g. path escape): audit + re-raise
            self._audit(name, args, f"REFUSED_PATH:{e}", target)
            self._hook("tool_done", name, args, status="refused")
            raise
        except Exception as e:  # Tool failure ≠ violation; audited, re-raised
            self._audit(name, args, f"TOOL_ERROR:{type(e).__name__}:{e}", target)
            self._hook("tool_done", name, args, status="error")
            raise
        elapsed = time.monotonic() - t0
        # The time limit is enforced INSIDE the tools (a command is killed
        # at its timeout). Here the call has already finished: refusing it
        # now would report work that happened as not done — the model
        # would run it again. A slow success is audited as slow, and kept.
        self._audit(name, args,
                    f"OK_SLOW:{elapsed:.0f}s" if elapsed > timeout else "OK",
                    target)
        _post = self._hook("tool_done", name, args, status="ok")
        if _post.get("note"):
            self._audit(name, args, f"HOOK_NOTE:{str(_post['note'])[:200]}",
                        target)
        # Constraints: for write/execute tools, attach the operator's relevant
        # rules to the result so the model reads them NEXT TO the action it
        # just took (or is about to take) — not from memory.
        if (spec.blast_radius in (BlastRadius.WRITE, BlastRadius.EXECUTE)
                and self.constraints_root is not None):
            try:
                from .constraints import relevant_block
                cb = relevant_block(self.constraints_root, args)
                if cb and isinstance(result, dict):
                    result["constraints"] = cb
                elif cb:
                    result = {"result": result, "constraints": cb}
            except Exception as _swallowed:
                log_swallowed("mediator.constraints", _swallowed)  # Constraints must never break a tool result
        return result

    def _hook(self, event: str, name: str, args: dict, **extra) -> dict:
        """2.9: run the operator's hooks for one event. Never raises; a
        broken hook never blocks or breaks a call (only exit 2 blocks)."""
        if self.hooks_root is None:
            return {}
        try:
            from .cronops import HookStateError, run_hooks
            from .secrets_guard import minimize_args
            return run_hooks(self.hooks_root, event,
                             {"tool": name, "args": minimize_args(args),
                              **extra})
        except HookStateError as error:
            return {"ran": 0, "blocked": True, "note": None,
                    "reason": f"hook state failed closed: {error}",
                    "error": str(error)}
        except Exception as _swallowed:
            log_swallowed("mediator.hooks", _swallowed)
            return {}

    def activate_pack(self, limits) -> None:
        """From now on, every call must fit this pack's limits."""
        from .pack_limits import save_active
        self.pack_limits[limits.name] = limits
        try:
            save_active(self.pack_record, self.pack_limits)
        except OSError:
            pass                              # Limits still hold in memory

    def credential_filter(self) -> list[str] | None:
        """Secret names shell commands may receive: None = no pack active
        (no extra limit); otherwise only names every active pack allows."""
        if not self.pack_limits:
            return None
        allowed: set[str] | None = None
        for lim in self.pack_limits.values():
            names = set(lim.credential_access)
            allowed = names if allowed is None else allowed & names
        return sorted(allowed or ())

    _PATH_TOOLS = ("list_files", "read_file", "write_file", "edit_file", "search_files",
                   "make_office_file")

    def _own_plan(self, path) -> bool:
        """This chat's plan: the model is told where its file is, so reading it
        is no question for the user."""
        from .plan_file import entry_of
        e = entry_of(self.root, str(getattr(self, "plan_chat", "") or ""), ("open", "draft", "done"))
        return e is not None and Path(e["path"]).resolve() == Path(path)

    def _only_reading(self, name: str, args: dict) -> bool:
        """This call can only look, and not at a private place: a reading file
        tool, or a command made of reading commands."""
        import os
        from .outside import inside, looked_at, may_look, paths_in_command
        work = Path(getattr(self, "work_dir", None) or self.root).resolve()
        if name in ("read_file", "list_files", "search_files"):
            try:
                p = (work / os.path.expanduser(str(args.get("path") or "."))).resolve()
            except (OSError, ValueError):
                return False
            return self._own_plan(p) or may_look(p, name == "list_files")
        if name != "run_command":
            return False
        from .action_risk import only_reads
        cmd = str((args or {}).get("cmd") or "")
        if not only_reads(cmd) or args.get("cwd"):
            return False
        looked = looked_at(cmd, work)
        return all(p in looked or inside(p, self.outside_ok) for p in paths_in_command(cmd, work))

    def _outside(self, name: str, args: dict):
        """(folder, path) when this file-tool call reaches outside the project
        into a folder not allowed yet; None otherwise (inside, allowed, or a
        place that is never allowed — the tool refuses that with the reason)."""
        if not isinstance(args, dict):
            return None
        if name in ("run_command", "process_start") and not getattr(self, "_by_user", False):
            # A command names paths too; the user's own!cmd is theirs. A
            # key/credential place is refused outright.
            from .outside import folder_of, inside, looked_at, never_reason, no_drive, paths_in_command
            low = str(args.get("cmd") or "").lower()
            if any(t.lower() in low for t in getattr(self, "banned_tokens", ())):
                return None              # The tool refuses it as banned, with that reason
            work = Path(getattr(self, "work_dir", None) or self.root).resolve()
            from .look_inside import shell_texts
            from .sandbox import fenced
            texts = shell_texts(str(args.get("cmd") or ""), work)
            # What the command only looks at needs no question, whatever else it does
            looked = set() if args.get("cwd") or getattr(self, "tainted", False) else \
                looked_at(str(args.get("cmd") or ""), work)
            only_looked = None
            # behind the box a script can't write outside anyway: only what the
            # command itself names is asked for
            for p in (p for text, cwd in (texts[:1] if fenced(self) else texts)
                      for p in paths_in_command(text, work, cwd)):
                why = never_reason(p)
                if why:
                    raise Violation(f"the command names '{p}' — it can't be used: {why}")
                if not inside(p, self.outside_ok) and p not in self.outside_exact:
                    if p in looked:
                        only_looked = only_looked or (folder_of(p), p)
                        continue
                    if no_drive(p):
                        raise Violation(f"there is no drive {p.anchor} on this computer, so '{p}' "
                                        "can't be right — find the real path")
                    return folder_of(p), p
            return only_looked if self._only_reading(name, args) else None
        if name not in self._PATH_TOOLS:
            return None
        raw = args.get("path") or ("." if name in ("list_files", "search_files") else "")
        if not isinstance(raw, str) or not raw.strip():
            return None
        import os
        from .outside import folder_of, inside, never_reason, no_drive
        _exact = getattr(self, "outside_exact", set())
        work = Path(getattr(self, "work_dir", None) or self.root).resolve()
        try:
            p = (work / os.path.expanduser(raw)).resolve()
        except (OSError, ValueError):
            return None
        # Already-allowed wins over everything (: a folder the user chose sits
        # under the notebook root — no second card)
        if inside(p, self.outside_ok) or p in _exact:
            return None
        if p == work or work in p.parents:
            # In the no-project notebook even an INSIDE-root write picks the
            # work folder once — the card suggests it, and the write is redone
            # under the chosen folder.
            if self.notebook and name in ("write_file", "edit_file", "make_office_file"):
                if self.suggest_dir is not None:
                    return Path(self.suggest_dir), p
                from .work_folder import suggest as _suggest
                return _suggest(""), p
            return None
        if never_reason(p):
            return None
        if no_drive(p):
            raise Violation(f"there is no drive {p.anchor} on this computer, so '{raw}' can't be "
                            "right — find the real path")
        return folder_of(p), p

    def _ask_scope(self, name: str, args: dict, target: str) -> bool:
        """A site or host outside the allowed list: ask. yes = this chat, always =
        saved to the project's list.
        """
        if self.approver is None or not target:
            return False
        from .approvals import _digest_args, ask_operator
        key = (name, "scope", target.lower())
        if key in self._declined:
            return False

        from . import ask_card as C

        def _keep() -> str:
            from .engagement import scope_add
            return scope_add(self.root, target)
        ok, note = ask_operator(
            self.root, self.approver, name, args, "G2", target,
            f"{target} isn't in this project's allowed sites — yes allows it for this "
            "chat, always saves it for the project",
            allow_always=True, heading="a site outside the list", on_always=_keep,
            card=C.site(target))
        if ok:
            if not hasattr(self, "scope_ok"):
                self.scope_ok = set()
            self.scope_ok.add(target.lower())
            self._cs_add("granted_sites", target.lower())
            self._audit(name, args, f"OK_SCOPE:{note[:80]}", target)
            return True
        if "declined" in note:
            self._declined.add(key)
            self.remember_chat_state({"declined": self.declined_serialized()})
        return False

    def declined_serialized(self) -> list:
        """The chat's remembered nos in a jsonl-friendly shape (tuples → lists)."""
        return [list(k) for k in getattr(self, "_declined", set())]

    def _ask_outside(self, name: str, spec: "ToolSpec", args: dict,
                     folder: Path, path: Path) -> bool:
        if self.approver is None:
            return False
        from .approvals import _digest_args, ask_operator
        key = (name, _digest_args(args or {}))
        fkey = ("outside", str(folder).lower())      # A "no" covers the folder, any call
        if key in self._declined or fkey in self._declined:
            self._audit(name, args, "REFUSED_OPERATOR", None)
            raise Violation(f"the user already said no to using {folder} in this chat — "
                            "don't ask again. Tell the user you didn't use it, or continue "
                            "another way inside the project")
        from .outside import addable, save
        # A whole drive or the home folder is too wide to allow: yes allows
        # exactly this file (or this listing) for the chat.: a folder that
        # merely doesn't EXIST yet is not "wide" — the ladder's suggestion is
        # usually born right here; allowing creates it.
        _why_not = addable(folder)
        wide = bool(_why_not) and _why_not != "no such folder"

        def _keep() -> str:
            save(self.root, folder)
            return f"{folder} saved for this project (/add-dir to see or remove)"
        from . import ask_card as C
        command = name in ("run_command", "process_start")
        _ladder = self.notebook and not wide and not command
        ok, note = ask_operator(
            self.root, self.approver, name, args, "G2", str(folder),
            (f"{path} is outside this project — yes allows this one call only "
             "(a whole drive or home folder is never allowed)" if wide and command else
             f"{path} is outside this project — yes allows this one file for this chat "
             "(a whole drive or home folder is never allowed)" if wide else
             f"{path} is outside this project — yes allows the folder {folder} "
             "for this chat, always saves it for this project"),
            allow_always=not wide, heading=("where should this be written?"
                                            if _ladder else "outside the project"),
            on_always=_keep,
            card=(C.first_folder(folder) if _ladder else
                  C.folder(path, folder, wide, name in ("write_file", "edit_file", "make_office_file"),
                           always=not wide)))
        once = getattr(note, "picked", "") == "once"
        if ok:
            # A surface may answer redirect:<folder> — the operator named a
            # different place; allow THAT folder and have the model redo the
            # write there (the chat itself never moves).
            if note and note.startswith("redirect:"):
                dest = Path(note[len("redirect:"):].strip() or str(folder))
                try:
                    dest = dest.expanduser().resolve()
                except OSError:                      # noqa: PERF203
                    pass
                self.outside_ok.add(dest)
                self._cs_add("granted_dirs", str(dest))
                try:                           # The user named it: birth it
                    dest.mkdir(parents=True, exist_ok=True)
                except OSError:
                    pass
                self._audit(name, args, f"OK_REDIRECT:{str(dest)[:80]}", None)
                raise Violation(
                    f"the user moved this write to {dest} — that folder is "
                    f"allowed for this chat; redo the call with the file "
                    f"placed under {dest} now")
            if once:
                if not wide:
                    self._allow_once(self.outside_ok, folder)
                elif not command:
                    self._allow_once(self.outside_exact, Path(path).resolve())
            elif wide and not command:
                self.outside_exact.add(Path(path).resolve())   # This file, for the chat
                self._cs_add("granted_files", str(Path(path).resolve()))
            elif wide:
                pass                       # A command over a whole drive: this call only
            else:
                self.outside_ok.add(folder)
                self._cs_add("granted_dirs", str(folder))
                if _ladder:                    # Born here, at the yes
                    try:
                        folder.mkdir(parents=True, exist_ok=True)
                    except OSError:
                        pass
            self._audit(name, args, f"OK_OUTSIDE:{note[:80]}", None)
            if _ladder and Path(path).resolve() != Path(folder).resolve():
                # the notebook's first write: the suggestion was allowed —
                # the work now lives under it, so the call is redone there
                raise Violation(
                    f"the work folder is now {folder} (allowed for this "
                    f"chat) — redo the call with the file placed under "
                    f"{folder} now")
            return True
        if "declined" in note:
            self._declined.add(key)
            self._declined.add(fkey)
            self.remember_chat_state({"declined": self.declined_serialized()})
            self._audit(name, args, "REFUSED_OPERATOR", None)
            want = note.partition("what they want instead: ")[2]
            raise Violation(f"the user said no to using {folder} — '{path}' was not used. "
                            + (f"What they want instead: {want}. " if want else "")
                            + "Don't ask again in this chat; tell the user, or continue "
                            "another way inside the project")
        self._audit(name, args, "REFUSED_OPERATOR", None)
        raise Violation(f"{note} — '{path}' was not used. Do not retry it; "
                        "continue another way or ask the user")

    def _ask(self, name: str, spec: "ToolSpec", args: dict,
             grade: str | None, why: str, allow_always: bool = True,
             heading: str | None = None, hint: str | None = None,
             card: dict | None = None) -> bool:
        """Put a gated call to the operator. True = run it. A refusal or an
        expired question raises the reason, so the model is told the operator
        said no (and does not just retry).
        """
        if self.approver is None:
            return False
        from .approvals import _digest_args, ask_operator
        key = (name, _digest_args(args or {}))
        if key in self._declined:            # Asked once already: no nagging
            self._audit(name, args, "REFUSED_OPERATOR", None)
            raise Violation(f"assist: the operator already said no to this "
                            f"exact '{name}' call this session — do not "
                            "ask again; continue another way")
        # Same-kind ask repeating (3rd+ time in this chat): nudge the model
        # to propose a lasting allowance instead of letting the question
        # come back every session (paper: remember-the-answer principle).
        _kind = (heading or "need")
        _n = getattr(self, "_ask_counts", {})
        _n[_kind] = _n.get(_kind, 0) + 1
        self._ask_counts = _n
        if _n[_kind] == 3:
            self._note_before_next = (
                "The user has answered " + str(_n[_kind]) +
                " of these (" + _kind + ") this session. If the work will " 
                "need it again, say so plainly and propose saving the "
                "permission for the whole chat/project — do not just "
                "continue silently.")

        if grade is None:
            try:
                from .autonomy import grade_of
                grade = grade_of(name, spec.blast_radius.value,
                                 overrides=self.grade_overrides, args=args,
                                 tainted=bool(getattr(self, "tainted", False)))
            except Exception:
                grade = "G3"
        from .autonomy import AutonomyEngine, budget_exceeded_card, grant_target
        if getattr(self, "_approval_budget", None) is None:
            self._approval_budget = AutonomyEngine()
        if not self._approval_budget.approval_budget_ok():
            hint = hint or budget_exceeded_card()
        detail = None
        if spec.describe is not None:
            try:
                detail = spec.describe(args)
            except Exception:
                detail = None
        ok, note = ask_operator(self.root, self.approver, name, args, grade,
                                grant_target(name, args, spec), why,
                                allow_always=allow_always, detail=detail,
                                heading=heading, hint=hint, card=card)
        self._picked = getattr(note, "picked", "")
        if ok:
            self._audit(name, args, f"OK_APPROVED:{note[:80]}", None)
            return True
        if self._picked == "show":           # Not a no: they want to see it first
            self._audit(name, args, "SHOW_FIRST", None)
            raise Violation(f"not run yet — {note}")
        if "declined" in note:
            self._declined.add(key)
        self._audit(name, args, "REFUSED_OPERATOR", None)
        raise Violation(f"assist: {note} — '{name}' was not run. Do not "
                        "retry it; continue another way or ask the operator")

    def take_note_before_next(self) -> str | None:
        """Consume the recurrence nudge: the note travels ONCE (the loop
        carries it into the next model call's messages)."""
        note = getattr(self, "_note_before_next", None)
        self._note_before_next = None
        return note

    def _audit(self, name: str, args: dict, status: str, target: str | None) -> None:
        line = {
            "ts": round(time.time(), 3),
            "call": name,
            "args_hash": hashlib.sha256(
                json.dumps(args, sort_keys=True, default=str).encode()
            ).hexdigest()[:16],
            "target": target,
            "status": status,
        }
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        from . import audit_chain
        audit_chain.append_record(self.audit_path, line)
