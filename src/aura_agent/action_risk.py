"""action_risk.py — what a command does, not which website it names.

  read / download reading or fetching for the work (curl -o, git clone, a
                    package the project already lists): never asks
  run_outside downloading AND running outside code (curl | sh, installing
                    a package the project doesn't list, npx <pkg>): asks once
                    per task
  send sending things out (uploads, POST/PUT, curl -d, scp/rsync to
                    a remote, git push, nc): asks every time
  gone wiping or dropping something no copy of the project's files
                    brings back (a database, docker's volumes): asks every time
  computer closing the user's programs by name: asks once per chat
  local none of these: the normal assist level decides

These few rules catch the clear cases by the words a command uses, whatever the
program is called. What they can't see is look_inside.py's job, and the safe
box's.
"""
from __future__ import annotations

import json
import os
import re
import shlex
from pathlib import Path

# git push, also with options in between (git -C dir push) or behind an alias
GIT_PUSH = (r"\bgit\s+(?:(?:-[cC]|--git-dir|--work-tree|--namespace)[ =]\S+\s+|--?[\w-]+(?:=\S+)?\s+)*push\b"
            r"|\balias\.\w+[= ]['\"]?push\b")
_URL = re.compile(r"https?://[^\s'\"<>|)]+", re.I)
_SEND = [
    r"\bcurl\b[^|;&]*\s(-d\b|--data(?:-\w+)?\b|-F\b|--form\b|-T\b|--upload-file\b)",
    r"\bcurl\b[^|;&]*\s(-X|--request)\s*(POST|PUT|PATCH|DELETE)\b",
    r"\bwget\b[^|;&]*--(post-data|post-file|method=(POST|PUT|PATCH|DELETE))",
    r"\b(Invoke-WebRequest|Invoke-RestMethod|iwr|irm)\b[^|;&]*-(Method\s+(Post|Put|Patch|Delete)|Body|InFile)\b",
    r"\b(scp|sftp|ftp)\b",
    r"\brsync\b[^|;&]*\s[\w.-]+@?[\w.-]+:\S",
    GIT_PUSH,
    r"\b(nc|ncat|netcat)\b\s",
    r"\brequests\.(post|put|patch|delete)\(|urllib\.request\.Request\([^)]*data=|\bhttp\.client\b",
    r"\b(gh|glab)\s+(release\s+upload|gist\s+create|api\b[^|;&]*-X\s*(POST|PUT|PATCH|DELETE))",
    r"\btwine\s+upload\b|\bdotnet\s+nuget\s+push\b|\bnpm\s+publish\b|\bcargo\s+publish\b|\bdocker\s+push\b",
]
_PIPE_RUN = re.compile(
    r"(curl|wget|iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b[^|]*\|\s*(sudo\s+)?"
    r"(sh|bash|zsh|python3?|py|node|perl|ruby|iex|Invoke-Expression)\b", re.I)
_INSTALL = re.compile(
    r"\b(?:(?:python3?|py)\s+-m\s+)?(pip3?|uv\s+pip|pipx|uv\s+add|uv\s+tool\s+install|poetry\s+add|"
    r"npm|pnpm|yarn|bun|gem|cargo|go|composer|brew|apt(?:-get)?|winget|choco|scoop)\s+"
    r"(install|add|i|get)\b([^;&|]*)", re.I)
_NPX = re.compile(r"\b(npx|pnpx|bunx|uvx)\s+(?:-y\s+|--yes\s+)?([@\w./-]+)", re.I)
_DOWNLOAD = re.compile(
    r"\b(curl|wget|iwr|Invoke-WebRequest|git\s+clone|git\s+fetch|git\s+pull|pip3?\s+download|"
    r"npm\s+pack|svn\s+checkout)\b", re.I)



def _declared(work_dir) -> set[str]:
    """The packages the project already lists (lower case)."""
    out: set[str] = set()
    w = Path(work_dir or ".")
    for f in ("requirements.txt", "requirements-dev.txt", "requirements_dev.txt"):
        try:
            for ln in (w / f).read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"\s*([A-Za-z0-9_.-]+)", ln)
                if m and not ln.strip().startswith(("#", "-")):
                    out.add(m.group(1).lower())
        except OSError:
            pass
    try:
        txt = (w / "pyproject.toml").read_text(encoding="utf-8", errors="replace")
        out |= {m.lower() for m in re.findall(r'"([A-Za-z0-9_.-]+)\s*(?:[<>=!~;\[]|")', txt)}
    except OSError:
        pass
    try:
        pj = json.loads((w / "package.json").read_text(encoding="utf-8"))
        for k in ("dependencies", "devDependencies", "optionalDependencies"):
            out |= {n.lower() for n in (pj.get(k) or {})}
    except (OSError, ValueError):
        pass
    for f, rx in (("Cargo.toml", r'^\s*([A-Za-z0-9_-]+)\s*='), ("go.mod", r"^\s*([\w./-]+)\s+v")):
        try:
            out |= {m.lower() for m in re.findall(rx, (w / f).read_text(encoding="utf-8"), re.M)}
        except OSError:
            pass
    return out


def _packages(args: str) -> list[str]:
    """Package names in an install command's arguments (flags, files and
    -r/-e targets left out)."""
    words = args.split()
    out, skip = [], False
    for w in words:
        if skip:
            skip = False
            continue
        if w in ("-r", "--requirement", "-e", "--editable", "-c", "--constraint", "-t",
                 "--target", "--index-url", "-i", "--extra-index-url", "--prefix"):
            skip = True
            continue
        if w.startswith("-") or w in (".", "..") or "/" in w or "\\" in w or w.endswith(
                (".txt", ".toml", ".json", ".lock", ".whl", ".tar.gz", ".zip")):
            continue
        name = re.split(r"[<>=!~@\[]", w.strip("'\""))[0].lower()
        if name:
            out.append(name)
    return out


def classify(cmd: str, work_dir=None) -> tuple[str, str]:
    """(kind, what) for a shell command — see the module docstring."""
    c = str(cmd or "")
    for rx in _SEND:
        m = re.search(rx, c, re.I)
        if m:
            return "send", m.group(0)[:80]
    kind, what = _by_its_words(c)
    if kind:
        return kind, what
    m = _CLOSES.search(c)
    if m:
        return "computer", next(g for g in m.groups() if g).strip("\"'")
    m = _PIPE_RUN.search(c)
    if m:
        return "run_outside", "downloads and runs a script (" + m.group(0)[:60] + ")"
    for m in _INSTALL.finditer(c):
        pkgs = _packages(m.group(3) or "")
        if not pkgs:
            continue                     # Npm install / pip install -r …: the project's own list
        new = [p for p in pkgs if p not in _declared(work_dir)]
        if new:
            return "run_outside", "installs " + ", ".join(new[:4]) + \
                (f" (+{len(new) - 4})" if len(new) > 4 else "")
    m = _NPX.search(c)
    if m and m.group(2).lower().split("@")[0] not in _declared(work_dir):
        return "run_outside", f"downloads and runs {m.group(2)}"
    if _DOWNLOAD.search(c) or _URL.search(c):
        return "download", ", ".join(sorted({u.split('/')[2] for u in _URL.findall(c)
                                             if u.count('/') >= 2}))[:120] or "the web"
    return "local", ""


_SENDS = {"push", "publish", "deploy", "upload", "release", "send"}
_WIPES = {"destroy", "drop", "prune", "purge", "wipe", "flushall", "flushdb", "dropdb"}
_JUST_LOOKS = {"list", "ls", "view", "status", "show", "info", "help", "get", "describe",
               "--help", "-h", "--dry-run", "--dryrun", "download"}
_REMOTE = re.compile(r"^(s3|gs|gcs|az|azure|b2|r2|sftp|ftp|ssh|rsync)://|^[A-Za-z][\w-]+:(?![\\/])", re.I)
_SQL_WIPE = re.compile(r"\b(drop\s+(table|database|schema|collection)|truncate\s+table|delete\s+from"
                       r"|dropDatabase|flushall|flushdb)\b", re.I)
_CLOSES = re.compile(
    r"\b(?:killall|pkill)\s+(?:-\S+\s+)*([^\s;&|]+)|\btaskkill\b[^;&|]*?/im\s+([^\s;&|]+)"
    r"|\bStop-Process\b[^;&|]*?-(?:Process)?Name\s+([^\s;&|]+)"
    r"|\b(poweroff|halt|logoff|Stop-Computer|Restart-Computer)\b", re.I)
# Programs whose own words mean something else (git stash push, npm prune): git
# has its rule above, package scripts are read by look_inside.py
_OWN_WORDS = {"git", "npm", "pnpm", "yarn", "bun", "bunx", "npx", "make", "gmake", "pip", "pip3", "uv",
              "poetry", "cargo", "go", "python", "python3", "py", "node", "deno", "ruby", "perl",
              "bash", "sh", "zsh", "cmd", "powershell", "pwsh", "cp", "mv", "rm", "mkdir", "touch",
              "sed", "awk", "code", "set", "export", "call", "del", "copy", "move", "write-output",
              "write-host", "dotnet", "adb", "new-item", "copy-item", "remove-item", "man"}


def words(part: str) -> list[str]:
    """One command's words, quotes taken off, without `sudo`, `env` or X=1."""
    try:
        w = [x.strip("\"'") for x in shlex.split(part.strip(), posix=False)]
    except ValueError:
        w = part.split()
    while w and (w[0].lower() in ("sudo", "env", "time", "nohup", "exec", "cross-env", "command", "&", "then", "do")
                 or re.match(r"^\w+=", w[0])):
        w.pop(0)
    return w


def program(w: list[str]) -> str:
    """The program's bare name: C:\\x\\Aws.EXE -> aws."""
    name = re.split(r"[\\/]", w[0])[-1].lower() if w else ""
    return re.sub(r"\.(exe|cmd|bat|ps1)$", "", name)


def _by_its_words(cmd: str) -> tuple[str, str]:
    """Sending or wiping, told by the words any program's command uses."""
    for part in _parts(cmd):
        w = words(part)
        prog = program(w)
        if not prog or prog in _OWN_WORDS or prog in _READS or prog in _READS_BUT:
            continue
        low = [x.lower() for x in w[1:]]
        if any(x in _JUST_LOOKS for x in low):
            continue
        # a word after a flag is that flag's value (-c Release, --build release)
        plain = [x for i, x in enumerate(low) if not x.startswith("-")
                 and not (i and re.match(r"^--?[a-z][\w-]*$", low[i - 1]))]
        verbs = {v for x in plain[:2] for v in re.split(r"[:]", x)}
        far = [x for x in w[1:] if _REMOTE.match(x)]
        shown = " ".join(w)[:80]
        if verbs & _SENDS or "--prod" in low or (
                verbs & {"copy", "cp", "sync", "move", "mv", "put"} and far and far[-1] == w[-1]) or (
                far and "://" in far[-1] and prog not in ("curl", "wget", "psql", "mysql", "redis-cli",
                                                          "mongosh", "mongo") and len(plain) > 2
                and w[-1] in (far[-1], "--recursive")):
            return "send", shown
        if verbs & _WIPES or ("reset" in verbs and verbs & {"db", "database"}) or _SQL_WIPE.search(part):
            return "gone", shown
    return "", ""


# ------------------------------------------------------- only reading --
# Commands that can't change anything, whatever their arguments …
_READS = {"ls", "dir", "cat", "head", "tail", "grep", "egrep", "fgrep", "printf", "echo", "pwd",
          "wc", "stat", "file", "which", "where", "du", "df", "whoami", "uname", "jq", "realpath",
          "readlink", "basename", "dirname", "cut", "tr", "nl", "true", "false", "test", "cd",
          "id", "nproc", "lscpu", "lsblk", "lspci", "lsusb", "free", "uptime", "ps", "cmp", "diff",
          "sha256sum", "md5sum", "get-childitem", "gci", "get-content", "gc", "select-string",
          "get-item", "test-path", "get-location", "resolve-path", "findstr", "type", "ver", "more"}
# … the ones that show names, not what is inside
LISTS = {"ls", "dir", "find", "fd", "tree", "stat", "du", "df", "where", "which", "cd", "pwd",
         "get-childitem", "gci", "get-item", "test-path", "resolve-path"}
# … and commands that only read unless one of these arguments is there
_READS_BUT = {
    "find": r"-(exec|execdir|ok|okdir|delete|fprint|fprint0|fprintf|fls)\b",
    "fd": r"(^|\s)(-x|-X|--exec|--exec-batch)\b", "rg": r"--(pre|hostname-bin)\b",
    "sort": r"(^|\s)(/[oO]|-[a-zA-Z]*o|--output|--compress-program)", "tree": r"(^|\s)-[a-zA-Z]*o\b",
    "date": r"(^|\s)(-s|--set)|(^|\s)\d", "hostname": r"\S"}
_GIT_READS = {"status", "log", "diff", "show", "ls-files", "blame", "rev-parse", "describe", "fsck"}
_TAR_LIST = re.compile(r"""^tar\s+(-?t[zjJvaf]*|--list)(\s+("[^"]*"|'[^']*'|-f|[^\s-]\S*))*$""")
# Throwing output away, or joining errors to it, writes no file
NO_FILE = re.compile(r"(\d|&)?>\s*(/dev/null|\$null|nul)(?=$|[\s;&|)])|\d>&\d", re.I)
_VERSION = re.compile(r"^[\w.+-]+\s+(--version|-version|-V|version)$")
_SED_PRINT = re.compile(r"""^sed\s+-n\s+(['"]?)[\d,$ ;p]+\1(\s+[^\s-]\S*)*$""")


def only_reads(cmd: str) -> bool:
    """True when nothing in the command can change a file, a setting or a
    program: every part is a known reading command. Anything not understood
    (a substitution, a redirect to a file, a script) is False."""
    c = str(cmd or "").strip()
    c = NO_FILE.sub(" ", c)
    if not c or len(c) > 4000 or re.search(r"[`<>]|\$\(|\(|\)|[\\^]&|\{|\}", _plain(c)):
        return False
    # An escaped quote opens nothing: what looks quoted after it is a command
    if "^" in re.sub(r'"[^"\n]*"', "", c) if os.name == "nt" else re.search(r"\\[\"']", c):
        return False
    # Windows' own shell reads on inside single quotes: 'a & del b' deletes b
    if os.name == "nt" and any(re.search(r"[&|<>]", q) for q in re.findall(r"'[^'\n]*'", re.sub(r'"[^"\n]*"', "", c))):
        return False
    for part in _parts(c):
        part = part.strip()
        if not part:
            continue
        w0 = part.split()[0]
        if "=" in w0 or "/" in w0 or "\\" in w0:      # A setting, or a program by its path
            return False
        name, rest = w0.lower(), part[len(w0):].strip()
        if _VERSION.match(part) or _SED_PRINT.match(part) or _TAR_LIST.match(part):
            continue
        if name in _READS_BUT:
            if re.search(_READS_BUT[name], rest):
                return False
            continue
        if name == "git":
            word = rest.split()[0] if rest else ""
            if word not in _GIT_READS or re.search(r"--(output|ext-diff|textconv|lost-found)\b", rest):
                return False
            continue
        if name == "uniq" and len([w for w in rest.split() if not w.startswith("-")]) > 1:
            return False                         # Its second name is a file it writes
        if name not in _READS and name != "uniq":
            return False
    return True


def _plain(c: str) -> str:
    """The command without what stands in single quotes (the shell reads
    nothing in there); double quotes still run substitutions."""
    return re.sub(r"'[^'\n]*'", "''", re.sub(r'"[^"`$\n]*"', '""', c))


def _parts(c: str) -> list[str]:
    """The commands joined by ; && || | & or a new line, quotes kept whole."""
    return [p for _, p in joined(c)]


def joined(c: str) -> list[tuple[str, str]]:
    """(what stands before it, the command) for each command of a line."""
    out, cur, q, i, by = [], "", "", 0, ""
    while i < len(c):
        ch = c[i]
        if q:
            q = "" if ch == q else q
        elif ch in "'\"":
            q = ch
        elif ch in ";|\n" or (ch == "&" and c[i - 1:i] not in ("<", ">") and c[i + 1:i + 2] != ">"):
            out.append((by, cur))                     # Not the & of 2>&1 or &>file
            by = c[i:i + 2] if c[i:i + 2] in ("&&", "||") else ch
            cur, i = "", i + len(by)
            continue
        cur += ch
        i += 1
    return out + [(by, cur)]
