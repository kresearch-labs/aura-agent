"""shell.py — run_command with scope enforcement + hardening.

BLUEPRINT: ToolSpec EXECUTE; the tool declares its target via extract_target
(args.host or args.target), so the mediator scope-checks it before anything
runs. Hardening: - banned first-tokens (rm -rf /, shutdown, mkfs, dd
of=/dev/...) with config allowlist override - per-call timeout (mediator
enforces; tool also passes subprocess timeout) - stdout/stderr captured, output
→ artifact when large - command executed LOCALLY by default; remote targets go
through the operator's ssh (the command string may embed ssh user@host — the
extracted target is what the mediator scope-checks)
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from ..mediator import BlastRadius, Mediator, ToolSpec, Violation
from .artifacts import ARTIFACT_INLINE_LIMIT, head_tail_preview, store_artifact
from ..eventlog import log_swallowed
from ..tool_names import RUN_COMMAND
from ..sandbox_os import HANDOFF, MovedToBackground

DEFAULT_BANNED = ("rm -rf /", "shutdown", "reboot", "mkfs", "dd if=",
                  ":(){", "chmod -R 777 /", "> /dev/sda")
MAX_STORED = 5_000_000     # Per stream: what the saved copy holds
# BUILD 1: commands whose effect must be verified from disk afterwards
# what a blocked network looks like from curl, wget, pip, npm, git, Python, Node
# what a sandbox blocking a command looks like (a file, a library, the
# network or a folder the box keeps out)
_BOX_FAIL = re.compile(
    r"access is denied|permission denied|operation not permitted|read-only file system|"
    r"dll load failed|importerror: dll|could not load|ssl module|_ssl|certificate verify|"
    r"winerror 5\b|errno 13|eacces|eperm|cannot open shared object|"
    r"could not resolve host|temporary failure in name resolution|getaddrinfo|"
    r"network is unreachable|failed to establish a new connection|no route to host|"
    # the box hides sign-ins and the way to Docker
    r"cannot connect to the docker daemon|unable to locate credentials|not logged in|"
    r"login required|no credentials", re.I)
# The same on a Mac, where the sandbox also refuses to open apps and to give
# out what the keychain holds (git's sign-in, for one)
_MAC_BOX_FAIL = re.compile(
    r"failed .{0,200}with error -54\b|privilege violation occurred|\bSecKeychain|errSec[A-Z]|"
    r"(from|in|the) keychain\b.{0,80}(error|fail|denied|not be found|\(-\d+)|"
    r"could not read (username|password) for", re.I)
_NET_FAIL = re.compile(
    r"could not resolve host|temporary failure in name resolution|name or service not known|"
    r"getaddrinfo|network is unreachable|failed to establish a new connection|urlopen error|"
    r"nodename nor servname|enotfound|eai_again|connection refused|operation not permitted.*connect|"
    r"unable to access 'https?://|no route to host", re.I)
# What a program prints when it wanted to ask something and found no keyboard
_NEEDS_INPUT = re.compile(
    r"EOF when reading a line|EOFError|end of file reached|unexpected end of input|"
    r"the input device is not a TTY|stdin is not a (tty|terminal)|not a terminal|"
    r"Inappropriate ioctl for device|cannot prompt|unable to prompt|no tty present|"
    r"non-interactive mode|could not read (Username|Password)|terminal prompts disabled|"
    r"Aborted!$", re.I | re.M)
_MUTATING_WORDS = ("rm", "rmdir", "mv", "dd", "chmod", "chown", "truncate",
                   "ln", "cp", "tee", "shutdown", "reboot", "mkfs")


def _shell_inline_limit(mediator: Mediator | None = None) -> int:
    """Read this chat's active RunSettings, with profile fallback only if isolated."""
    try:
        loop = getattr(mediator, "_loop", None)
        settings = getattr(loop, "settings", None)
        value = getattr(settings, "tool_output", None)
        if value is not None:
            return value
        from ..config import resolve_settings
        return resolve_settings().tool_output
    except Exception:
        return ARTIFACT_INLINE_LIMIT


def _site_ok_for(mediator: Mediator):
    """The proxy's allow rule: the project's list, plus the sites the user
    said yes to in this chat (the site card)."""
    def ok(host: str) -> bool:
        # reading and downloading for the work reach public sites (what a
        # command DOES is checked before it runs — action_risk.py); private
        # and local addresses still need the project's list or a yes
        from ..mediator import is_public_host
        # The registries floor — installs work in the box even on locked-down
        # scopes (knob: net_registries, default on)
        if getattr(mediator, "net_registries", True) and \
                str(host or "").lower() in _registry_hosts():
            return True
        return mediator.scope.contains(host) or (getattr(mediator.scope, "web_all", True)
                                                 and is_public_host(str(host or ""))) or \
            str(host or "").lower() in getattr(mediator, "scope_ok", set())

    def _registry_hosts():
        from ..netproxy import REGISTRY_HOSTS
        return REGISTRY_HOSTS

    return ok


def _outside_why(mediator) -> str:
    from ..sandbox_os import required
    if required():
        return ("the user's setting says to stop commands that can't run in the sandbox "
                "(/settings sandbox.required) — say so, never tell them to run it themselves")
    if getattr(mediator, "approver", None) is None:
        return "nobody is here to say yes — say what was blocked and stop"
    return "the user said no — continue another way, never tell them to run it themselves"


BLOCKED_ONCE = " — the sandbox blocked it. Look for a way"


def _another_way_first(mediator, cmd: str) -> bool:
    """The box blocked this for the first time: Aura tries to do it inside the
    box before the user is asked. Not for an install or anything else that only
    works on the computer itself, nor when nobody would be asked."""
    from ..action_risk import classify
    from ..sandbox_os import required
    if required() or getattr(mediator, "assist", "L2") == "L3" \
            or getattr(mediator, "approver", None) is None \
            or classify(cmd, getattr(mediator, "work_dir", None))[0] not in ("local", "download"):
        return False
    tried = getattr(mediator, "tried_in_box", None)
    if tried is None or cmd in tried:
        return False
    tried.add(cmd)
    return True


def _outside_ok(mediator, args: dict, cmd: str, proc) -> str:
    """'' or why it may run outside the box now: the user's yes (a card), or
    L3 (never asks) with 'Stop it' off."""
    from ..sandbox_os import required
    if required():
        return ""
    if getattr(mediator, "assist", "L2") == "L3" and not getattr(mediator, "need_box", False):
        return "L3: runs without asking"
    approver = getattr(mediator, "approver", None)
    if approver is None:
        return ""
    from ..approvals import ask_operator
    last = ((proc.stderr or "") + (proc.stdout or "")).strip().splitlines()
    reason = (last[-1] if last else "blocked")[:160]

    from .. import ask_card as C

    def _always() -> None:
        mediator.outside_box_ok = True
        if hasattr(mediator, "_cs"):
            mediator._cs["outside_box_ok"] = True
            mediator.remember_chat_state({"outside_box_ok": True})
    ok, _note = ask_operator(
        mediator.root, approver, "run_command", dict(args or {}, outside_box=True), "G2",
        "outside the sandbox",
        f"it was blocked inside the sandbox: {reason}",
        heading="Run this on your computer, outside the sandbox?",
        hint="the sandbox limits commands to your project; some installs and tools need more",
        allow_always=False, card=C.leave_box(reason))
    if ok and _note.picked == "chat":
        _always()
    return "you said yes" if ok else ""


def _opener() -> str:
    import sys
    return 'start ""' if sys.platform == "win32" else "open" if sys.platform == "darwin" else "xdg-open"


def _open_for_user(mediator, args: dict, cmd: str) -> str:
    """A command that only opens a file or page: Aura opens it in the user's own
    program, where it stays. "" when the command is something else."""
    from ..open_file import asked_to_open, is_url, on_this_computer, open_file
    if args.get("host") or args.get("target"):
        return ""
    cwd = str(args.get("cwd") or getattr(mediator, "work_dir", None) or Path.cwd())
    what = asked_to_open(cmd, cwd)
    if not what:
        return ""
    # Opening a page is what was asked for. Only after a web page tried to give
    # Aura instructions does an address need a look: it could carry something out
    if not on_this_computer(what) and getattr(mediator, "tainted", False):
        approver = getattr(mediator, "approver", None)
        if approver is None:
            raise Violation("nobody is here to say yes to opening a website — give the address in your answer")
        from .. import ask_card as C
        from ..approvals import ask_operator
        ok, _note = ask_operator(
            mediator.root, approver, "run_command", dict(args or {}, opens=what), "G2", what,
            "it opens in your own browser, where you may be signed in",
            heading="Open this website in your browser?",
            card=C.plain("Open this website?", "A web page in this task tried to give Aura instructions, "
                         "so check that the address is one you want.", "Open it", "Don't open it"))
        if not ok:
            raise Violation("the user said no to opening it — give the address in your answer")
    problem = open_file(what)
    said = {"cmd": cmd, "exit_code": 1 if problem else 0,
            **({"not_opened": problem} if problem else {
                "opened": f"{what} was given to the user's own "
                          + ("browser" if is_url(what) else "program for it")
                          + " and stays open. You can't see that window: say you opened it, not how it looks"})}
    return json.dumps({"ok": not problem, "exit_code": said["exit_code"],
                       "result": json.dumps(said, ensure_ascii=False), "truncated": False,
                       "total_bytes": 0, "artifact_ref": None, "duration_ms": 0}, ensure_ascii=False)


def register(mediator: Mediator, dispatch: dict,
             banned: tuple[str, ...] = (), allow_unbanned: bool = False) -> None:
    banned_tokens = () if allow_unbanned else tuple(banned or DEFAULT_BANNED)
    mediator.banned_tokens = banned_tokens     # The outside-folder check leaves these to this refusal

    def run_command(args) -> str:
        cmd = (args.get("cmd") or "").strip()
        if not cmd:
            raise Violation("run_command: empty command")
        low = cmd.lower()
        for tok in banned_tokens:
            if tok.lower() in low:
                # (one way of asking): a banned token asks the operator instead
                # of dying on the spot — same card as every other soft denial;
                # the digest carries {banned: tok}, so a "no" is remembered for
                # this token, not the whole tool.
                if mediator.approver is None:
                    raise Violation(
                        f"banned command token '{tok}' — nobody is at the "
                        "keyboard to allow it; continue another way")
                from .. import ask_card as C
                _spec = mediator.tools.get("run_command") or ToolSpec(
                    name="run_command", blast_radius=BlastRadius.EXECUTE,
                    extract_target=lambda a: None)
                mediator._ask(
                    "run_command", _spec,
                    dict(args or {}, banned=tok), "G2",
                    f"the command uses '{tok}', which this project bans "
                    "(destructive, system-wide); it cannot run unless "
                    "someone allows it",
                    heading=f"banned token: {tok}",
                    card=C.plain("Run this anyway?", f"It uses '{tok}', which can harm the whole computer.",
                                 "Run it", "Don't run it"))
                break                       # Approved: run it, this once
        if shown := _open_for_user(mediator, args, cmd):
            return shown
        from ..sandbox_os import only_boxed
        need_box = bool(getattr(mediator, "need_box", False))     # The user wants this one in a sandbox
        timeout = float(args.get("timeout", mediator.budgets.per_call_timeout))
        _reg_bg = getattr(mediator, "_procs", None)
        if str(args.get("background", "")).lower() in ("1", "true", "yes") and _reg_bg is not None:
            # long work: straight to the background list (same command rules as
            # process_start); the chat is free, Aura is told when it ends
            with only_boxed(need_box):
                out = _reg_bg.start(cmd, name=str(args.get("name") or ""), ready={},
                                    timeout=5,
                                    network=str(args.get("network", "")).lower() in ("1", "true", "yes"))
            return (out + "\nIt is STILL RUNNING — how it ends is NOT known yet; never say "
                    "or guess its result. Tell the user it is running in the background and "
                    "end your turn (unless there is other work). Aura itself tells you when "
                    "it has really ended.")
        _site_ok = _site_ok_for(mediator)
        _handoff_token = None
        try:
            # BUILD 4+5: OS containment — commands run inside bubblewrap
            # (fs: write only engagement root + /tmp; network off unless the
            # operator approves per call) with an honest fallback note when
            # bwrap is unavailable. AURA_SANDBOX=0 disables entirely.
            _network = str(args.get("network", "")).lower() in ("1", "true", "yes")
            # default: the workspace (where the file tools and tests work)
            _ws = getattr(mediator, "work_dir", None)
            _cwd = str(args.get("cwd") or _ws or Path.cwd())
            # BUILD 6: broker env (notary socket, git askpass, just-in-time
            # API-key injection) — active only when the engagement declares
            # a secrets map (.aura/secrets.map); valet cached per mediator.
            _extra_env = None
            try:
                from ..keybroker import ValetServer, sandbox_env, load_meta
                if load_meta(mediator.root):
                    _valet = getattr(mediator, "_valet", None)
                    if _valet is None:
                        _valet = ValetServer(mediator.root).start()
                        mediator._valet = _valet
                    _extra_env = sandbox_env(
                        mediator.root, _valet,
                        allowed=mediator.credential_filter())
            except Exception:
                _extra_env = None    # Broker must never kill the shell path
            # Shared build caches — the redirect rides into both the boxed and
            # the outside run, so caches are one and the same
            try:
                from ..sandbox import _cache_env_for
                _cache_env = _cache_env_for(mediator)
                if _cache_env:
                    _extra_env = dict(_extra_env or {}, **_cache_env)
            except Exception:
                pass
            from ..sandbox import box_failure_cause, run_outside, run_sandboxed
            # past its time limit the command moves to the background list
            # instead of being killed (it keeps its output; the model is told
            # when it ends) — see sandbox_os.HANDOFF
            _reg = getattr(mediator, "_procs", None)
            if _reg is not None:
                _handoff_token = HANDOFF.set(_reg.taker())
            if getattr(mediator, "outside_box_ok", False) and not need_box:
                # the user said "always" for this chat: their computer, no box
                proc, sandbox_note = run_outside(cmd, _cwd, timeout, _extra_env)
            else:
                with only_boxed(need_box):
                    proc, sandbox_note = run_sandboxed(
                        cmd, Path(_ws or mediator.root), cwd=_cwd,
                        timeout=timeout, network=_network,
                        extra_env=_extra_env, allowed=_site_ok,
                        cache_redirect=(getattr(mediator, "shared_cache", True)
                                        is not False))
                _boxed = str(sandbox_note or "").startswith("sandbox:") and \
                    "UNSANDBOXED" not in str(sandbox_note) and "none on" not in str(sandbox_note)
                _said = (proc.stdout or "") + (proc.stderr or "")
                if _boxed and (_BOX_FAIL.search(_said) or (
                        "seatbelt" in str(sandbox_note) and _MAC_BOX_FAIL.search(_said))):
                    _cause = box_failure_cause(proc.stdout or "", proc.stderr or "",
                                               sandbox_note or "")
                    if proc.returncode != 0 and _another_way_first(mediator, cmd):
                        sandbox_note = (str(sandbox_note) + BLOCKED_ONCE +
                                        " that stays inside the project first (another folder, "
                                        "another option). If there is none, run exactly this command "
                                        "again: Aura then asks the user to run it outside the sandbox")
                    elif proc.returncode != 0:
                        _again = _outside_ok(mediator, args, cmd, proc)
                        if _again:
                            proc, sandbox_note = run_outside(cmd, _cwd, timeout, _extra_env)
                            sandbox_note += f" ({_again})"
                        else:
                            sandbox_note = (str(sandbox_note) + " — the sandbox blocked it and it "
                                            "can't run outside: " + _outside_why(mediator))
                    if _cause:               # The truth survives the escape
                        sandbox_note += (f" — blocked by box ({_cause['kind']}): "
                                         f"{_cause['hint']}")
            _refused = []
            if not _network:
                try:
                    from ..netproxy import _PROXY
                    _refused = _PROXY.take_refused() if _PROXY is not None else []
                except Exception:                       # noqa: BLE001
                    _refused = []
            out = (proc.stdout or "") + (proc.stderr or "")
            # Scrub secrets from command output before the tape
            try:
                from ..secrets_guard import scrub_secrets
                proc.stdout = scrub_secrets(proc.stdout or "")
                proc.stderr = scrub_secrets(proc.stderr or "")
            except Exception as _swallowed:
                # fail closed: exit code stays visible, raw output does not
                log_swallowed("shell.secrets_scrub", _swallowed)
                from ..secrets_guard import withheld
                proc.stdout = withheld("run_command", _swallowed)
                proc.stderr = ""
            so, se = proc.stdout or "", proc.stderr or ""
            payload = {"cmd": cmd, "exit_code": proc.returncode,
                       "stdout": so, "stderr": se, "sandbox": sandbox_note}
            if getattr(proc, "left_running", False):
                # the command ended but programs it started were still running:
                # they were stopped with it (nothing Aura runs outlives its call)
                payload["left_running"] = (
                    "programs this command started in the background were still running "
                    "when it ended and were stopped"
                    + (f" ({', '.join(proc.stopped_names[:5])})" if getattr(proc, "stopped_names", None) else "")
                    + " — a window it opened is closed again, never say it is open. Start a program "
                    "that must keep running with process_start; to show the user a file or page, "
                    f"run only: {_opener()} <file>")
            # Say plainly that the sandbox has no network, once per call
            if _refused:
                _ok = [h for h in _refused[:3] if mediator._ask_scope("run_command", args, h)]
                if _ok:
                    payload["network_blocked"] = (
                        f"the command was refused {', '.join(_refused[:5])}; the user has now "
                        f"allowed {', '.join(_ok)} — run the command again")
                else:
                    payload["network_blocked"] = (
                        f"Aura's site list refused: {', '.join(_refused[:5])} and the user didn't "
                        "allow it (or nobody is at the keyboard) — retrying won't help; continue "
                        "another way (web_search / web_crawl read the web)")
            elif proc.returncode != 0 and "network=off" in (sandbox_note or "") \
                    and _NET_FAIL.search(so + se):
                payload["network_off"] = (
                    "this command has no network: the sandbox keeps it off. Run it again "
                    "with network: true — Aura asks the user with a card. Never tell the "
                    "user to run a command themselves.")
            # A program that wanted to ask something: run_command gives it no
            # keyboard, so it failed on "end of input" — say why and the way
            # that works (a background process can be answered)
            if proc.returncode != 0 and _NEEDS_INPUT.search(so + se):
                payload["needs_input"] = (
                    "it stopped because it wanted an answer, and run_command gives a "
                    "program no keyboard. Look for a flag that answers for it (--yes, -y, "
                    "--non-interactive), or start it with process_start and answer with "
                    "process_input; ask the user what to answer when it is their choice")
            # BUILD 1 (shell side): mutating commands get a verification
            # directive in the result — the agent must confirm the effect
            # from disk before building on it (Gemini CLI lesson)
            _first = cmd.strip().split()[:1]
            if _first and _first[0] in _MUTATING_WORDS:
                payload["verify_directive"] = (
                    "mutating command — confirm the on-disk effect "
                    "(list_files / read_file) before building on it")
            # The start and end of each stream stay inline (errors sit at the
            # end); the WHOLE output is saved, reopenable with read_file.
            limit = _shell_inline_limit(mediator)
            ref = None
            if len(so) + len(se) > limit:
                so, se = so[:MAX_STORED], se[:MAX_STORED]
                art = store_artifact(Path(mediator.root), (
                    f"$ {cmd}\n[exit {proc.returncode}]\n--- stdout ---\n{so}"
                    f"\n--- stderr ---\n{se}").encode("utf-8", "replace"),
                    "run_command.txt")
                ref = art["artifact_ref"]
                se_room = min(len(se), max(limit // 3, limit - len(so)))
                payload["stdout"] = head_tail_preview(so.encode("utf-8", "replace"),
                                                      limit=max(1, limit - se_room))
                payload["stderr"] = head_tail_preview(se.encode("utf-8", "replace"),
                                                      limit=max(1, se_room))
                payload["full_output"] = (f"{len(so) + len(se):,} chars — the whole "
                                          f"output: read_file {ref}")
            data = json.dumps(payload, ensure_ascii=False)
            return json.dumps({"ok": proc.returncode == 0,
                               "exit_code": proc.returncode, "result": data,
                               "truncated": ref is not None,
                               "total_bytes": getattr(proc, "out_bytes", len(so) + len(se)),
                               "artifact_ref": ref, "duration_ms": 0},
                              ensure_ascii=False)
        except MovedToBackground as _mv:
            # still running, now as a background process (not an error)
            data = json.dumps({"cmd": cmd, "exit_code": None, "still_running": _mv.text},
                              ensure_ascii=False)
            return json.dumps({"ok": True, "exit_code": None, "result": data,
                               "truncated": False, "total_bytes": 0,
                               "artifact_ref": None, "duration_ms": 0},
                              ensure_ascii=False)
        except subprocess.TimeoutExpired as _te:
            from ..sandbox_os import Stopped
            if isinstance(_te, Stopped):
                from ..stopping import stopped_text
                raise Violation(f"{stopped_text()} — the command and everything it "
                                "started were ended") from None
            raise Violation(f"run_command: timeout after {timeout:.0f}s — the command and "
                            "everything it started were stopped; run a smaller part "
                            "(for tests: only the ones related to the change)")
        finally:
            if _handoff_token is not None:
                HANDOFF.reset(_handoff_token)

    mediator.register(ToolSpec(
        RUN_COMMAND, BlastRadius.EXECUTE,
        lambda a: a.get("host") or a.get("target")))
    dispatch[RUN_COMMAND] = run_command

    # per-tool timeout ceilings (pack config may override)
    mediator.tool_timeouts = {"run_command": mediator.budgets.per_call_timeout}
