"""look_inside.py — what a command really runs.

`npm run release` says nothing about what it does; the script it names does. A
command is followed into what it starts — package scripts, Makefile targets,
shell files, encoded text, the program text of a script — so it is judged by
that, not by its name (action_risk.py has the few plain rules).

What still can't be read ahead (a delete whose target is worked out while it
runs, text made and run in one go) is harmless behind the safe box, which stops
it at the project's edge. Without a box on this computer it asks, once per
script in a chat.
"""
from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path
from typing import NamedTuple

from . import action_risk as R

MAX_READ = 400_000          # A script longer than this is not read ahead
DEEP = 4                    # A script that starts a script that starts a script …


class Layer(NamedTuple):
    kind: str               # "shell" · "code" · "dark" (can't be read ahead)
    text: str               # What it runs; for "dark": why it can't be read
    name: str               # Where it was found ("" = the command itself)
    cwd: Path


_SHELL_EXT = {".sh", ".bash", ".zsh", ".command", ".ps1", ".bat", ".cmd"}
_CODE_EXT = {".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".mts", ".rb", ".pl", ".php"}
_CODE_RUN = {"python", "python3", "py", "node", "deno", "ruby", "perl", "php", "tsx", "ts-node", "bun"}
_SHELLS = {"bash", "sh", "zsh", "dash", "powershell", "pwsh", "cmd"}
_PM = {"npm", "pnpm", "yarn", "bun"}


def _file(name: str, cwd: Path) -> Path | None:
    try:
        p = (cwd / os.path.expanduser(name)).resolve()
        return p if p.is_file() else None
    except (OSError, ValueError):
        return None


def _open(p: Path, cwd: Path) -> Layer:
    kind = "shell" if p.suffix.lower() in _SHELL_EXT else "code"
    try:
        raw = p.read_bytes()[:MAX_READ + 1]
    except OSError:
        return Layer("dark", "Aura can't read this script", p.name, cwd)
    if len(raw) > MAX_READ:
        return Layer("dark", "it is too long to read ahead", p.name, cwd)
    if not p.suffix and raw[:2] == b"#!" and re.match(rb"#!.*\b(ba|z|da)?sh\b", raw):
        kind = "shell"
    return Layer(kind, raw.decode("utf-8", "replace"), p.name, cwd)


def _package_script(name: str, cwd: Path) -> list[Layer]:
    for d in (cwd, *cwd.parents):
        f = d / "package.json"
        if not f.is_file():
            continue
        try:
            scripts = json.loads(f.read_text(encoding="utf-8")).get("scripts") or {}
        except (OSError, ValueError, AttributeError):
            return []
        return [Layer("shell", str(scripts[n]), n, d)
                for n in (f"pre{name}", name, f"post{name}") if scripts.get(n)]
    return []


def _make_target(w: list[str], cwd: Path) -> list[Layer]:
    names, file, i = [], None, 1
    while i < len(w):
        if w[i] in ("-C", "--directory", "-f", "--file") and i + 1 < len(w):
            if w[i] in ("-C", "--directory"):
                cwd = (cwd / w[i + 1]).resolve()
            else:
                file = w[i + 1]
            i += 1
        elif not w[i].startswith("-") and "=" not in w[i]:
            names.append(w[i])
        i += 1
    mk = next((p for n in ([file] if file else ["GNUmakefile", "makefile", "Makefile"])
               if (p := _file(n, cwd))), None)
    if mk is None:
        return []
    rules: dict[str, tuple[list[str], list[str]]] = {}
    now: list[str] = []
    text = re.sub(r"\\\r?\n[ \t]*", " ", mk.read_text(encoding="utf-8", errors="replace")[:MAX_READ])
    for ln in text.splitlines():
        if ln.startswith("\t"):
            for t in now:
                rules[t][1].append(ln.strip().lstrip("@-+"))
            continue
        m = re.match(r"^([^\s:=#][^:=#]*)::?(?!=)\s*([^#;=]*)(?:;(.*))?$", ln)
        if m:
            now = m.group(1).split()
            for t in now:
                r = rules.setdefault(t, ([], []))
                r[0].extend(m.group(2).split())
                if m.group(3):
                    r[1].append(m.group(3).strip())
    todo = names or [t for t in rules if not t.startswith(".")][:1]
    out, seen = [], set()
    while todo:
        t = todo.pop(0)
        if t in seen or t not in rules:
            continue
        seen.add(t)
        todo += rules[t][0]
        if rules[t][1]:
            out.append(Layer("shell", "\n".join(rules[t][1]), f"make {t}", cwd))
    return out


_B64 = re.compile(r"[A-Za-z0-9+/_-]{8,}={0,2}")
_DECODES = re.compile(r"\bbase64\s+(-d|-D|--decode|-di)\b|\bcertutil\b.*-decode|FromBase64String", re.I)
_INTO_SHELL = re.compile(r"\|\s*(?:sudo\s+)?(sh|bash|zsh|iex|Invoke-Expression|python3?|node|perl|ruby)"
                         r"\s*(-s\b|-)?\s*(?=$|[;&|\n)])", re.I)
_ENC_ARG = re.compile(r"\s-(?:e|ec|enc|encodedcommand)\s+[\"']?([A-Za-z0-9+/=]{8,})", re.I)


def _decode(s: str, wide: bool = False) -> str | None:
    try:
        raw = base64.b64decode(s + "=" * (-len(s) % 4), validate=False)
        out = raw.decode("utf-16-le" if wide else "utf-8")
        return out if out.isprintable() or "\n" in out else None
    except (ValueError, UnicodeDecodeError):
        return None


def _made_and_run(cmd: str, cwd: Path) -> list[Layer]:
    """Text that is handed to a shell instead of being written out."""
    out = []
    m = _ENC_ARG.search(cmd)
    if m and re.search(r"\b(powershell|pwsh)", cmd, re.I):
        text = _decode(m.group(1), wide=True)
        out.append(Layer("shell", text, "the encoded text", cwd) if text else
                   Layer("dark", "its text is encoded and can't be read", "", cwd))
    m = _INTO_SHELL.search(cmd)
    if m and not R._PIPE_RUN.search(cmd):
        before = cmd[:m.start()]
        first = R.words(re.split(r"&&|;|\n", before)[-1].split("|")[0])
        prog = R.program(first)
        kind = "shell" if m.group(1).lower() in ("sh", "bash", "zsh", "iex", "invoke-expression") else "code"
        if _DECODES.search(before):
            texts = [t for s in _B64.findall(before) if (t := _decode(s))]
            out += ([Layer(kind, t, "the encoded text", cwd) for t in texts] or
                    [Layer("dark", "its text is encoded and can't be read", "", cwd)])
        elif prog in ("echo", "printf"):
            out.append(Layer(kind, " ".join(first[1:]), "the text it pipes", cwd))
        elif prog in ("cat", "type", "gc", "get-content") and len(first) > 1 and (p := _file(first[1], cwd)):
            out.append(_open(p, cwd)._replace(kind=kind))
        else:
            out.append(Layer("dark", "it runs text that is only made while it runs", "", cwd))
    if re.search(r"(^|[;&|\n]\s*)eval\s+[\"']?[$`]", cmd):
        out.append(Layer("dark", "it runs text that is only made while it runs", "", cwd))
    return out


def _starts(part: str, cwd: Path) -> list[Layer]:
    """What one command starts, where that can be found on this computer."""
    w = R.words(part)
    if not w:
        return []
    prog, rest = R.program(w), w[1:]
    plain = [x for x in rest if not x.startswith("-")]
    if prog in _PM and plain:
        if plain[0] in ("run", "run-script") and len(plain) > 1:
            return _package_script(plain[1], cwd)
        if plain[0] in ("test", "start", "stop", "restart") or prog != "npm":
            found = _package_script(plain[0], cwd)
            if found or prog != "bun":
                return found
    if prog in ("make", "gmake", "nmake", "mingw32-make"):
        return _make_target(w, cwd)
    if prog in _SHELLS:
        for i, x in enumerate(rest):
            if re.fullmatch(r"-[a-zA-Z]*c|/[ck]|-command", x, re.I):
                # the rest of the line as it stands, its outer quotes taken off
                at = part.lower().find(x.lower(), len(w[0]))
                text = part[at + len(x):].strip()
                if text[:1] in "\"'" and text[-1:] == text[:1]:
                    text = text[1:-1]
                return [Layer("shell", text, "", cwd)]
    if prog in _CODE_RUN:
        for i, x in enumerate(rest):
            if x in ("-c", "-e", "--eval", "-p", "-r") and i + 1 < len(rest):
                return [Layer("code", rest[i + 1], "", cwd)]
            if x == "-m":
                return []                    # A module: a tool, or tests
    if prog in _SHELLS or prog in _CODE_RUN or prog in ("source", "."):
        for x in plain:
            if x in ("run", "exec", "/c"):   # Deno run x.ts
                continue
            p = _file(x, cwd)
            if p is None:
                return []
            got = _open(p, cwd)
            return [got if got.kind == "dark" else
                    got._replace(kind="code" if prog in _CODE_RUN else "shell")]
        return []
    if re.search(r"[\\/]", w[0]) or Path(w[0]).suffix.lower() in _SHELL_EXT:
        p = _file(w[0], cwd)
        if p and (p.suffix.lower() in _SHELL_EXT | _CODE_EXT or not p.suffix):
            try:
                script = bool(p.suffix) or p.open("rb").read(2) == b"#!"
            except OSError:
                script = False
            return [_open(p, cwd)] if script else []
    return []


def layers(cmd: str, work) -> list[Layer]:
    """The command itself, then everything it is known to start."""
    top = Layer("shell", str(cmd or ""), "", Path(work or ".").resolve())
    out, todo, seen = [top], [(top, 0)], {(top.text, "shell")}
    while todo and len(out) < 60:
        lay, deep = todo.pop(0)
        if deep >= DEEP:
            continue
        cwd = lay.cwd
        found = _made_and_run(lay.text, cwd)
        for part in R._parts(lay.text):
            w = R.words(part)
            if R.program(w) in ("cd", "pushd", "set-location") and len(w) > 1:
                to = w[2] if w[1].lower() == "/d" and len(w) > 2 else w[1]
                try:
                    cwd = (cwd / os.path.expanduser(to)).resolve()
                except (OSError, ValueError):
                    pass
                continue
            try:
                found += _starts(part, cwd)
            except (OSError, ValueError, RuntimeError):
                found.append(Layer("dark", "Aura couldn't look at what it starts", "", cwd))
        for f in found:
            if (f.text, f.kind) in seen:
                continue
            seen.add((f.text, f.kind))
            f = f if f.name else f._replace(name=lay.name)
            out.append(f)
            if f.kind == "shell":
                todo.append((f, deep + 1))
    return out


# A delete in a program's text …
_CODE_DELETES = re.compile(
    r"\b(rmtree|rmSync|rmdirSync|unlinkSync|removeSync|deleteRecursively|remove_dir_all|FileUtils\.rm\w*|rimraf"
    r"|(?:os|fs|fsp|promises)\.(?:remove|unlink|rmdir|removedirs|rm))\s*\(\s*([^)\n]{0,120})", re.I)
# … whose target is written out, inside the project
_PLAIN_TARGET = re.compile(r"""^[rbu]?(['"])(?![/\\~]|[A-Za-z]:|\.\.)(?:(?!\1)[^{}$])*\1\s*(,|$)""")
# … or is a temporary folder it made itself
_TEMP = re.compile(r"\b(tmp|temp)\w*|mkdtemp|tempfile", re.I)
_SHELL_DELETES = re.compile(
    r"(?:^|[;&|(\n]\s*|\b(?:sudo|then|do|xargs)\s+)(rm|rmdir|rd|del|erase|Remove-Item|ri)\s+([^;&|\n]*)", re.I)
_COMPUTED = re.compile(r"\$\(|`|\$\{?\w+|%[\w~]+%|![\w]+!")


def _computed_delete(lay: Layer) -> bool:
    from .outside import _expand_vars
    if lay.kind == "code":
        return any(not _PLAIN_TARGET.match(m.group(2).strip()) and not _TEMP.search(m.group(2))
                   for m in _CODE_DELETES.finditer(lay.text))
    for m in _SHELL_DELETES.finditer(lay.text):
        left = re.sub(r"\$env:|\$null", "", _expand_vars(m.group(2)))
        if _COMPUTED.search(left) and not _TEMP.search(left):
            return True
    return False


_CODE_SENDS = re.compile(
    r"\b(?:requests|httpx|session|axios|client)\.(?:post|put|patch|delete)\s*\(\s*([^,)\n]{0,120})"
    r"|\b(smtplib|paramiko|ftplib|nodemailer)\b", re.I)
_HERE = re.compile(r"localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]|^['\"]/", re.I)


def judge(cmd: str, work, fenced: bool) -> tuple[str, str, str]:
    """(kind, what, where): the plain rules on the command and on every shell
    text it starts; then, with no safe box here, what can't be read ahead
    ("dark"). `where` names the script it was found in."""
    all_ = layers(cmd, work)
    kind, what = R.classify(all_[0].text, all_[0].cwd)
    if kind not in ("local", "download"):
        return kind, what, ""
    from .autonomy import shell_is_g3
    for lay in all_[1:]:
        if lay.kind != "shell":
            continue
        k, w = R.classify(lay.text, lay.cwd)
        if k not in ("local", "download"):
            return k, w, lay.name
        if shell_is_g3(lay.text):
            return "reaches", " ".join(lay.text.split())[:80], lay.name
    if not fenced:
        for lay in all_:
            if lay.kind == "dark":
                return "dark", lay.text, lay.name
            if _computed_delete(lay):
                return "dark", "it deletes files it only picks while it runs", lay.name
            if lay.kind == "code":
                for m in _CODE_SENDS.finditer(lay.text):
                    if m.group(2) or not _HERE.search(m.group(1) or ""):
                        return "dark", "it can send things out of this computer", lay.name
    return kind, what, ""


def shell_texts(cmd: str, work) -> list[tuple[str, Path]]:
    """Every shell text this command runs, with the folder it runs in."""
    return [(x.text, x.cwd) for x in layers(cmd, work) if x.kind == "shell"]


def names_used(cmd: str, work, names) -> list[str]:
    """Which of these environment names the command, or what it starts, uses."""
    text = "\n".join(x.text for x in layers(cmd, work) if x.kind != "dark")
    return [n for n in names if re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text)]
