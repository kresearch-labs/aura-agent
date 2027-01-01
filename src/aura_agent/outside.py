"""outside.py — folders outside the project that Aura's file tools may use.

Two lists: folders allowed for this chat (in memory, on the mediator) and
folders saved for the project (<notes>/outside_dirs.json). Some places are
never allowed — keys and credentials, Aura's own folder.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

FILE = "outside_dirs.json"

# where keys and credentials live: never read or written from a chat, at any
# asking level (the never-read file names in secrets_guard cover the rest)
_SECRET_DIRS = (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker",
                ".config/gcloud", ".config/gh", ".password-store")
# single files that hold tokens or passwords (git, pip upload, npm, curl/ftp)
_SECRET_FILES = (".netrc", ".git-credentials", ".pypirc", ".npmrc")
# inside Aura's own folder: where its program lives, and its key files
_AURA_NEVER_DIRS = ("tools", "python", "bin", "cache")
_AURA_KEY_FILES = ("keystore.json", "vault.json", "secrets.json")
_KEY_WORDS = ("secret", "token", "credential", "vault", "keystore", ".key", "password")


# Any other file that holds a sign-in, by its name: every program keeps its own
_LOGIN_FILE = re.compile(
    r"^\.?(.*(credential|passwd|password|secret|token|oauth|vault).*|auth|hosts|login|session|pgpass"
    r"|my\.cnf|boto|s3cfg|rclone|.*\.(pem|key|p12|pfx|kdbx))"
    r"(\.(json|toml|ini|conf|cfg|ya?ml|txt|db|sqlite|xml|lua))?$", re.I)
_login_seen: tuple[float, str, list[Path]] = (0.0, "", [])


def login_files() -> list[Path]:
    """Files in the home folder's hidden and settings folders whose names say
    they hold a sign-in (looked up again after a minute)."""
    global _login_seen
    import time
    home = Path.home()
    if time.monotonic() - _login_seen[0] < 60 and _login_seen[1] == str(home):
        return _login_seen[2]
    out, seen = [], 0
    try:
        dots = [p for p in home.iterdir() if p.name.startswith(".")]
    except OSError:
        dots = []
    skip = {".cache", ".aura", ".cargo", ".rustup", ".nvm", ".npm", ".pyenv", ".vscode"}
    deep = [home / ".config", home / ".local" / "share"]
    places = [p for p in dots if p.is_dir() and p.name not in skip] + deep[1:]
    for base in deep:
        try:
            places += [p for p in base.iterdir() if p.is_dir()]
        except OSError:
            pass
    files = [p for p in dots if p.is_file()]
    for d in places:
        try:
            for p in d.iterdir():
                seen += 1
                if seen > 5000:
                    break
                files.append(p)
        except OSError:
            continue
    out = [p for p in files if _LOGIN_FILE.match(p.name) and p.is_file() and not p.is_symlink()]
    _login_seen = (time.monotonic(), str(home), out)
    return out


def never_reason(path: Path) -> str | None:
    """Why `path` may never be used from a chat, or None."""
    p = Path(path).resolve()
    from .paths import aura_home
    try:
        rel = p.relative_to(aura_home().resolve())
    except ValueError:
        rel = None
    if rel is not None:
        # Aura's own folder: its keys and its installed program never;
        # everything else (settings, chats, skills, pblocks, memory, logs) is
        # asked for with a card, like any folder outside the project
        parts = [x.lower() for x in rel.parts]
        if parts and parts[0] in _AURA_NEVER_DIRS:
            return "it is Aura's installed program — changing it could break Aura"
        name = parts[-1] if parts else ""
        if name in _AURA_KEY_FILES or any(w in name for w in _KEY_WORDS):
            return "it holds Aura's keys"
        return None
    home = Path.home().resolve()
    for d in _SECRET_DIRS:
        try:
            p.relative_to((home / d).resolve())
            return f"~/{d} holds keys or credentials"
        except ValueError:
            continue
    for f in _SECRET_FILES:
        if p == (home / f).resolve():
            return f"~/{f} holds passwords or tokens"
    return None


def aura_program(path: Path) -> bool:
    """Inside Aura's own program (its code, guides, templates) — never its
    data. Readable from a chat: Aura's own instructions point the model at
    its guides (the pblock training docs); writing there stays refused."""
    try:
        here = Path(__file__).resolve().parent         # The aura_agent package
        Path(path).resolve().relative_to(here)
        return True
    except (ValueError, OSError):
        return False


def private(path: Path, names_only: bool = False) -> bool:
    """A place whose content is the user's own business, so even reading it
    asks first: keys, Aura's data, hidden folders and program data in the home
    folder (browsers keep sign-ins there), what other programs were started
    with, another computer, or a folder that holds all of these."""
    p = Path(path)
    if str(p).startswith("\\\\") or never_reason(p):
        return True
    from .paths import aura_home
    home, own = Path.home().resolve(), aura_home().resolve()
    if p == own or own in p.parents:
        return True
    if p == home or p in home.parents:
        return not names_only
    if home in p.parents:
        parts = p.relative_to(home).parts
        return parts[0].startswith(".") or parts[0].lower() in ("appdata", "library")
    if p.parts[1:2] in (("root",), ("home",), ("Users",)):      # Another person's home
        return True
    return p.parts[1:2] == ("proc",) and p.name in ("environ", "cmdline", "mem", "maps")


def no_drive(p: Path) -> bool:
    """A Windows path on a drive this computer doesn't have: a guess."""
    return os.name == "nt" and re.match(r"[A-Za-z]:", p.anchor) is not None and not os.path.exists(p.anchor)


def folder_of(path: Path) -> Path:
    """The folder to allow for a path: itself when it is a folder, else its
    parent (a file that doesn't exist yet counts as a file)."""
    p = Path(path).resolve()
    return p if p.is_dir() else p.parent


def _desktop_window(title: str, start, folder: bool, types=()) -> tuple[bool, str]:
    """Linux: the desktop's own chooser (GNOME's zenity, KDE's kdialog). Python's
    window there is its own drawing, not the one people know; Windows and macOS
    already open theirs through it. (False, "") = neither is installed."""
    import shutil
    import subprocess
    import sys
    if not sys.platform.startswith("linux"):
        return False, ""
    at = str(Path(start).expanduser().resolve()) if start else str(Path.home())
    kde = "kde" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    zenity = ["zenity", "--file-selection", f"--title={title}", f"--filename={at}/",
              *(["--directory"] if folder else [f"--file-filter={n} | {p}" for n, p in types])]
    kdialog = ["kdialog", "--title", title,
               *(["--getexistingdirectory", at] if folder else
                 ["--getopenfilename", at, "\n".join(f"{p}|{n}" for n, p in types)])]
    for argv in ([kdialog, zenity] if kde else [zenity, kdialog]):
        if not shutil.which(argv[0]):
            continue
        try:
            r = subprocess.run(argv, capture_output=True, text=True)
        except OSError:
            continue
        if r.returncode in (0, 1):           # 1 = cancelled; anything else: it couldn't open
            return True, r.stdout.strip() if r.returncode == 0 else ""
    return False, ""


def pick_folder(start: Path | None = None,
                title: str = "Choose a folder to allow outside the project") -> Path | None:
    """The engine's native folder dialog; None means the user cancelled.

    Desktop calls this on the engine host. There is deliberately no terminal
    input fallback here: a server request must never park waiting on stdin.
    """
    done, chosen = _desktop_window(title, start, folder=True)
    if done:
        return Path(chosen).expanduser().resolve() if chosen else None
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    try:
        root.withdraw()
        chosen = filedialog.askdirectory(
            parent=root,
            initialdir=str(Path(start).expanduser().resolve()) if start else None,
            title=title)
    finally:
        root.destroy()
    return Path(chosen).expanduser().resolve() if chosen else None


def pick_file(title: str, types: list[tuple[str, str]]) -> Path | None:
    """The same for one file; None means the user cancelled."""
    done, chosen = _desktop_window(title, None, folder=False, types=types)
    if done:
        return Path(chosen).expanduser().resolve() if chosen else None
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    try:
        root.withdraw()
        chosen = filedialog.askopenfilename(parent=root, title=title, filetypes=types)
    finally:
        root.destroy()
    return Path(chosen).expanduser().resolve() if chosen else None


def saved(eng: Path) -> list[Path]:
    try:
        raw = json.loads((Path(eng) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [Path(x) for x in raw.get("dirs", []) if isinstance(x, str)]


def save(eng: Path, folder: Path) -> None:
    dirs = [str(d) for d in saved(eng)]
    f = str(Path(folder).resolve())
    if f not in dirs:
        dirs.append(f)
    p = Path(eng) / FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"dirs": dirs}, indent=1), encoding="utf-8")


def remove(eng: Path, folder: Path) -> bool:
    f = str(Path(folder).resolve())
    dirs = [str(d) for d in saved(eng)]
    if f not in dirs:
        return False
    dirs.remove(f)
    (Path(eng) / FILE).write_text(json.dumps({"dirs": dirs}, indent=1), encoding="utf-8")
    return True


def inside(path: Path, folders) -> bool:
    p = Path(path).resolve()
    for f in folders:
        f = Path(f).resolve()
        if p == f or f in p.parents:
            return True
    return False


# Bug: the file tools asked before leaving the project, but a command didn't —
# `where r C:\ *parimal*` searched the whole drive. Paths a command names are
# checked the same way. Places every command touches anyway (the system,
# programs, temp) don't ask.
_WIN_Q = re.compile(r'"([A-Za-z]:[\\/][^"]*)"')
_WIN = re.compile(r"(?<![\w])([A-Za-z]:[\\/][^\s\"'|&;<>]*)")
_POSIX = re.compile(r"(?<![\w.:/\\-])((?:~|/)[\w.~/-]*)")
_REL = re.compile(r"(?<![\w.])(\.\.[\\/][^\s\"'|&;<>]*)")


def _system_dirs() -> list[Path]:
    import tempfile
    out = [Path(tempfile.gettempdir())]
    if os.name == "nt":
        for v in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
            if os.environ.get(v):
                out.append(Path(os.environ[v]))
    else:
        out += [Path(p) for p in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/opt",
                                  "/proc", "/sys", "/dev", "/tmp", "/var", "/run", "/snap",
                                  "/Applications", "/System", "/Library", "/private")]
    import sys
    out.append(Path(sys.prefix))                 # The Python running Aura
    return out


def _expand_vars(s: str) -> str:
    """%VAR% (Windows), $VAR and ${VAR} (POSIX), $env:VAR (PowerShell) →
    their values, so a path built from them is checked like any other."""
    def val(name: str, raw: str) -> str:
        v = os.environ.get(name)
        if v is None and name.upper() in _HOME_VARS:
            v = str(Path.home())          # $env:USERPROFILE on Linux, $HOME on Windows: the same folder
        return raw if v is None else v
    s = re.sub(r"\$env:(\w+)", lambda m: val(m.group(1), m.group(0)), s, flags=re.I)
    s = re.sub(r"%(\w+)%", lambda m: val(m.group(1), m.group(0)), s)
    s = re.sub(r"\$\{(\w+)\}|\$(\w+)", lambda m: val(m.group(1) or m.group(2), m.group(0)), s)
    if os.name != "nt":                   # $env:USERPROFILE\Desktop on Linux: home/u/Desktop
        home = re.escape(str(Path.home()))
        s = re.sub(home + r"\\[^\s\"';|&]*", lambda m: m.group(0).replace("\\", "/"), s)
    return s


_HOME_VARS = ("HOME", "USERPROFILE")


def paths_in_command(cmd: str, work: Path, start: Path | None = None) -> list[Path]:
    """Paths a shell command names that are outside `work` and not in a
    system place — the first word (the program) doesn't count. `cd` is
    followed: a relative path means what it means there, and a command that
    changes something after `cd ..` is outside too. `start`: the folder it
    begins in, when that isn't `work`."""
    from .action_risk import _parts, only_reads, program, words
    out: list[Path] = []
    here = Path(start or work).resolve()
    top = Path(work).resolve()
    for i, part in enumerate(_parts(str(cmd or ""))):
        if not part.strip():
            continue
        w = words(part)
        moves = program(w) in ("cd", "pushd", "set-location", "chdir")
        found = _paths_named(part, here, top, skip_first=i == 0)
        if moves:
            to = [x for x in w[1:] if x.lower() not in ("/d", "--", "-path")]
            try:
                here = (here / os.path.expanduser(_expand_vars(to[0] if to else "~"))).resolve()
            except (OSError, ValueError):
                pass
        elif not only_reads(part) and _counts(here, top):
            found.append(here)
        out += [p for p in found if p not in out]
    return out


def looked_at(cmd: str, work: Path, start: Path | None = None) -> set[Path]:
    """The paths of `paths_in_command` that the command only looks at, in places
    whose content is nobody's secret: no question for those, whatever the rest of
    the line does. Commands joined by | count as one: `cat x | sh` runs x."""
    from .action_risk import LISTS, joined, only_reads, program, words
    top, here = Path(work).resolve(), Path(start or work).resolve()
    lines: list[list[str]] = []
    for by, part in joined(str(cmd or "")):
        if by == "|" and lines:
            lines[-1].append(part)
        else:
            lines.append([part])
    ok: set[Path] = set()
    no: set[Path] = set()
    for line in lines:
        reads = all(only_reads(p) or not p.strip() for p in line)
        # PowerShell hands the files themselves on: a list piped there is read
        opens = any(program(words(p)) in ("get-content", "gc", "select-string") for p in line)
        for part in line:
            w = words(part)
            lists = program(w) in LISTS and not opens
            named = set(_paths_named(part, here, top, skip_first=False))
            moves = program(w) in ("cd", "pushd", "set-location", "chdir")
            may = reads and all(may_look(p, lists) for p in named | _wild(w, here))
            if not moves and _counts(here, top):      # Plain names mean a place outside too
                # git starts programs a folder's own settings name
                may = may and may_look(here, lists) and program(w) != "git"
                named.add(here)
            (ok if may else no).update(named)
            if moves:
                to = [x for x in w[1:] if x.lower() not in ("/d", "--", "-path")]
                try:
                    here = (here / os.path.expanduser(_expand_vars(to[0] if to else "~"))).resolve()
                except (OSError, ValueError):
                    return set()
    return ok - no


_WILD = re.compile(r"[*?\[]")


def _wild(w: list[str], here: Path) -> set[Path]:
    """Words with a wildcard in a path: the folder in front of it, which is what
    can turn up. A variable Aura can't read counts as the whole drive."""
    out = set()
    for x in w[1:]:
        x = _expand_vars(x)
        if _WILD.search(x) and re.search(r"[\\/]", x):
            head = re.split(r"[\\/](?=[^\\/]*[*?\[])", x, maxsplit=1)[0]
            out.add((here / os.path.expanduser(head + "/")).resolve())
        elif re.search(r"[$%]\w+.*[\\/]", x):
            out.add(Path(here.anchor))
    return out


def may_look(p: Path, lists: bool = False) -> bool:
    """Reading here needs no question. A wildcard or a whole folder counts for
    everything it can reach, so a folder that holds Aura's own data is private too."""
    from .paths import aura_home
    p = Path(p)
    while any(_WILD.search(x) for x in p.parts):
        p = p.parent
    if private(p, names_only=lists):
        return False
    return lists or p not in aura_home().resolve().parents


def _counts(p: Path, work_r: Path) -> bool:
    """Outside the project, and not a place every command touches anyway."""
    if p == work_r or work_r in p.parents:
        return False
    return not any(p == d or d in p.parents
                   for d in (x.resolve() for x in _system_dirs() if str(x)))


_HTTP_WORDS = {"get", "post", "put", "patch", "delete", "head", "options", "->", "=>"}


def _paths_named(cmd: str, work: Path, work_r: Path, skip_first: bool) -> list[Path]:
    # %USERPROFILE%\Downloads, $HOME/x, ${HOME}: a variable is the path it
    # names
    c = _expand_vars(str(cmd or ""))
    first = c.strip().split(None, 1)[0].strip("\"'") if skip_first and c.strip() else ""
    quoted = _WIN_Q.findall(c)
    bare = _WIN_Q.sub(" ", c)                 # A quoted path isn't read again in pieces
    found: list[str] = quoted + _WIN.findall(bare) + _REL.findall(bare)
    for p in _POSIX.findall(bare):
        # "/r", "/s" are Windows switches; a POSIX path has two parts or starts with ~
        if p.startswith("~") or p.strip("/").count("/") >= 1:
            found.append(p)
    # the root itself, as its own word (`ls /`, `find / -name x`): the whole
    # drive — not a "/" between two numbers (arithmetic)
    words = bare.split()
    for i, w in enumerate(words[1:], 1):
        if w.strip("\"'") == "/" and words[i - 1].strip("\"'(").lower() not in _HTTP_WORDS \
                and not (words[i - 1][-1:].isdigit()
                                          or (i + 1 < len(words) and words[i + 1][:1].isdigit())):
            found.append("/")
    out: list[Path] = []
    for raw in found:
        raw = raw.rstrip(".,;:)")
        if not raw or raw == first:
            continue
        try:
            p = (work / os.path.expanduser(raw)).resolve()
        except (OSError, ValueError):
            continue
        if _counts(p, work_r) and p not in out:
            out.append(p)
    return out


def _system_folder(f: Path) -> bool:
    """Where the operating system and installed programs live."""
    if os.name == "nt":
        roots = [os.environ.get(k) for k in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)")]
    else:
        roots = ["/bin", "/boot", "/dev", "/etc", "/lib", "/lib64", "/proc", "/sbin", "/sys",
                 "/usr/bin", "/usr/lib", "/usr/sbin", "/System", "/private/etc"]
        if f == Path("/usr"):
            return True
    return any(f.is_relative_to(Path(r).resolve()) for r in roots if r)


def addable(folder: Path) -> str | None:
    """Why `folder` can't be allowed as a whole, or None. A drive root or
    the whole home folder is too wide: allow the folder inside it."""
    f = Path(folder).resolve()
    if not f.is_dir():
        return "no such folder"
    if f == Path(f.anchor):
        return "a whole drive is too wide — allow the folder you need"
    if f == Path.home().resolve():
        return "your whole home folder is too wide — allow the folder you need"
    if _system_folder(f):
        return "it belongs to the computer's system — allow a folder with your own files"
    return never_reason(f)
