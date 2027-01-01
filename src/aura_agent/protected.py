"""protected.py — workspace paths the agent may not write directly.

These files steer or record the agent itself: its scope, the operator's rules,
memory and skills (injected into every prompt), its audit trail and receipts,
saved permissions and pending approvals, undo snapshots, and scripts/commands
the operator runs. Changing them with a plain write would let the model widen
its own scope, rewrite standing orders, plant prompt text that persists into
future sessions, approve itself, or edit its own record.

Each has a proper path instead (rules tools, todo_write, memory/skill tools,
the mediator's own audit writer), which writes through Python, not through
write_file / edit_file — so locking those two tools here does not break any
feature.

`shell_writes_protected` is BEST-EFFORT: it catches ordinary shell writes (`>`,
rm, mv, sed -i,...) to these paths so the assist gate treats them as risky; a
deliberately obfuscated command can still hide a path. Real enforcement needs
an OS sandbox (roadmap 2.8)."""
from __future__ import annotations

import re
from pathlib import Path

# relative to the engagement root, compared case-insensitively
_FILES = {
    "scope.json": "the agent's own scope — only the operator changes it",
    "constraints.md": "the operator's rules — read them with `rules`; "
                      "propose a change with rules_add / rules_remove "
                      "(the operator is always asked)",
    "audit.jsonl": "the audit trail — written only by the mediator",
    "events.jsonl": "the event log — written only by Aura",
    "resolution.jsonl": "Aura's resolution log — written only by Aura",
    "todos.jsonl": "the plan — change it with todo_write",
    "plan-files": "the plans — change them with todo_write",
    "tasks.json": "the task ledger — written only by Aura",
}
_DIRS = {
    "plan-files": "the plans — change them with todo_write; the user edits them by hand",
    "memories": "durable memory — written only through the memory tools",
    "skills": "skills — written only through the skill tools",
    "receipts": "run receipts — tamper-evident, never edited",
    "artifacts": "the artifact store — written only by Aura",
    "sessions": "session transcripts — written only by Aura",
    "pending": "pending approvals — operator only",
    "decided": "approval decisions — operator only",
    ".aura": "saved permissions and checkpoints — operator only",
    ".shadow": "undo snapshots — written only by Aura",
    "hooks": "operator scripts that run on events — operator only",
    "commands": "operator slash commands — operator only",
}


def protected_reason(rel: str) -> str | None:
    """Why `rel` (path relative to the engagement root) is protected, or
    None when the agent may write it."""
    parts = [p for p in rel.replace("\\", "/").split("/") if p and p != "."]
    if not parts:
        return None
    low = [p.lower() for p in parts]
    if len(low) == 1 and low[0] in _FILES:
        return _FILES[low[0]]
    if low[0] in _DIRS:
        return _DIRS[low[0]]
    return None


_NAMES = "|".join(re.escape(n) for n in list(_FILES) + list(_DIRS))
# a protected name as a path segment, at the workspace root
_PATH_RE = re.compile(rf"(?:^|[\s\"'=(])(?:\./)?(?:{_NAMES})(?=$|[/\s\"');|&])", re.I)
_WRITE_RE = re.compile(
    r"(>{1,2}|\btee\b|\brm\b|\brmdir\b|\bmv\b|\bcp\b|\bsed\s+-i|\btruncate\b|"
    r"\bdd\b|\bln\b|\bchmod\b|\bchown\b|\btouch\b|\bunlink\b|"
    r"\bOut-File\b|\bSet-Content\b|\bAdd-Content\b|\bRemove-Item\b|\bdel\b)", re.I)


# The operator's home-level Aura folder (trusted publisher keys, the skills
# registry and its trust records, signing keys) — outside the workspace, so
# the file tools can't reach it, but a shell command could.
_HOME_AURA_RE = re.compile(
    r"(~|\$HOME|\$\{HOME\}|%USERPROFILE%|\$env:USERPROFILE)[/\\]\.aura\b", re.I)


def _home_aura_literal(cmd: str) -> bool:
    try:
        from .paths import aura_home
        home = aura_home()
        low = cmd.lower().replace("\\", "/")
        return home.as_posix().lower() in low
    except Exception:
        return False


def shell_writes_protected(cmd: str) -> bool:
    """Best-effort: a shell command that writes to a protected path."""
    from .action_risk import NO_FILE
    if not cmd or not _WRITE_RE.search(NO_FILE.sub(" ", cmd)):
        return False
    return bool(_PATH_RE.search(cmd) or _HOME_AURA_RE.search(cmd)
                or _home_aura_literal(cmd))


# ---- execution-config caution tier ----------

# path fragments whose files a SYSTEM executes in some context — the tier
# warns before a silent agent write, it does not refuse
_CFG_DIR_FRAGMENTS = (".vscode/", ".idea/", ".git/hooks/", "launchagents/",
                      "autostart/")
_CFG_FILE_NAMES = ("package.json", "pubspec.yaml", "makefile")
_CFG_SUFFIXES = (".bashrc", ".zshrc", ".profile", ".plist", ".service")


def execution_config_reason(p: Path, root: Path) -> str | None:
    """Why this OUTSIDE-root path is an execution-config file the system may
    run later (one honest card before the write) — None when ordinary, or
    when p sits inside the project root (there the normal protected-files
    guard and the operator's choice of work folder already govern)."""
    try:
        rp, rr = Path(p).resolve(), Path(root).resolve()
    except OSError:
        return None
    if rr in rp.parents or rp == rr:
        return None
    joined = "/".join(rp.parts).lower()
    name = rp.name.lower()
    for frag in _CFG_DIR_FRAGMENTS:
        if any(x == frag.strip("/") for x in rp.parts) or frag in joined:
            why = frag.strip("/")
            break
    else:
        if name in _CFG_FILE_NAMES or any(name.endswith(s) for s in _CFG_SUFFIXES):
            why = name
        else:
            return None
    return (f"{rp.name} is a {why} file — the system may run it on its own "
            f"later; it asks once")


def _warn_execution_config(mediator, p: Path, root: Path) -> None:
    """One card for an execution-config write outside the project. Never
    blocks a chat: any failure inside the card lands as a Violation only."""
    why = execution_config_reason(p, root)
    if not why:
        return
    from .mediator import BlastRadius, ToolSpec   # Lazy: mediator imports us
    from .approvals import _digest_args
    caution_args = {"path": str(p), "execution_config": why}
    key = ("write_file", _digest_args(caution_args))
    seen_ok = getattr(mediator, "_cfg_ok", None)
    if seen_ok is None:
        seen_ok = mediator._cfg_ok = set()
    if key in seen_ok:
        return                                 # This exact write: already warned
    spec = (mediator.tools.get("write_file")
            or ToolSpec(name="write_file", blast_radius=BlastRadius.WRITE,
                        extract_target=lambda a: None))
    ok = mediator._ask(
        "write_file", spec, caution_args, "G2",
        f"{why} Write it anyway?",
        allow_always=False,
        heading="this file runs automatically")
    if ok:
        seen_ok.add(key)
        # the caution's yes crosses restarts, like every other allowance
        try:
            mediator.remember_chat_state({"cfg_ok": [list(k) for k in seen_ok]})
        except Exception:                                  # noqa: BLE001
            pass
