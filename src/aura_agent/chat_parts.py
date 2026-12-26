"""chat_parts.py — a long chat as a chain of chat files, indexed as it is written.

A chat is never squashed into summaries. Instead:

  - the chat's file is the CURRENT part. When it holds about PART_TOKENS of new
    chat, at the end of a finished exchange, it is moved into the chat's parts
    folder (<chat>.parts/part-0001.jsonl, …) unchanged, and a new part starts;
    what the model still sees is not copied, only pointed at.
  - every exchange gets ONE index line, written by code as it happens (when,
    tools, files, errors, where it is); the index call (memory_index.py) later
    adds what it was about and its subjects. Every closed part gets one master
    line (dates, topics).
  - before each answer, code searches the closed parts for the user's own words
    that match the message (auto_recall_items) and quotes a few, dated; the
    recall tool opens any exact spot, word for word.
  - when the model's view is full, the oldest part leaves the view and a code-
    made list of index lines says what left (dropped_list) — never a summary.
  - what the user asked to forget is hidden in everything the model sees
    (hide_pattern); the files keep it.
"""
from __future__ import annotations

import bisect
import json
import math
import os
import re
import threading
import time
from collections import Counter
from pathlib import Path

PART_TOKENS = 100_000         # A chat file holds about this much chat
CHARS_PER_TOKEN = 4
RECALL_MAX_CHARS = 12_000     # What one recall of the exact spot gives back (~3k tokens)

_STOP = set("""a an the and or but if then to of in on at for with from by is are was were be
been it its this that these those i you we they he she me my our your us them as so do does
did not no yes can could would should will just also into out up down over than there here what
which who how why when where all any some more most other such only own same too very s t now
let lets please ok okay""".split())


# ------------------------------------------------------------------ files --
def parts_dir(chat_path: Path) -> Path:
    p = Path(chat_path)
    if p.is_dir():
        # The loop sometimes hands us the chat's directory (…/base_chat) and
        # sometimes the file (…/base_chat/chat.jsonl). Normalize to the file
        # so the .parts folder always resolves beside it.
        p = p / "chat.jsonl"
    return p.with_name(p.stem + ".parts")


def part_files(chat_path: Path) -> list[Path]:
    d = parts_dir(chat_path)
    return sorted(d.glob("part-*.jsonl")) if d.is_dir() else []


def _read_jsonl(path: Path) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        pass
    return out


def read_jsonl_from(path: Path, offset: int = 0) -> list[dict]:
    """The records of a jsonl file from a byte offset on — the file's size at
    some earlier moment, so always the start of a line."""
    out = []
    try:
        with open(path, "rb") as f:
            f.seek(max(0, int(offset or 0)))
            for raw in f:
                try:
                    out.append(json.loads(raw.decode("utf-8", "replace")))
                except json.JSONDecodeError:
                    continue
    except OSError:
        pass
    return out


def _append(path: Path, rec: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def current_part(chat_path: Path) -> int:
    return len(part_files(chat_path)) + 1


def head_tokens(chat_path: Path) -> int:
    """About how much NEW chat the current part holds — what was carried over
    from the part before (the model's view) doesn't count again."""
    total = 0
    try:
        with Path(chat_path).open(encoding="utf-8", errors="replace") as f:
            for ln in f:
                if '"carried": true' in ln:
                    continue
                total += len(ln)
    except OSError:
        return 0
    return total // CHARS_PER_TOKEN


def dropped_list(chat_path: Path, keep_exchanges: int, max_lines: int = 60,
                 skip: set | None = None) -> str:
    """What left the model's view at its limit, made by code from the index
    (one bookmark per exchange, written as it happened) — never a summary.
    skip: whole-chat ordinals pinned by the task (they are NOT left out)."""
    p = Path(chat_path)
    rows = index_entries(p)
    if skip:
        rows = [r for i, r in enumerate(rows, start=1) if i not in skip]
    rows = rows[:-keep_exchanges] if 0 < keep_exchanges < len(rows) else (
        [] if keep_exchanges >= len(rows) else rows)
    if not rows:
        return ""
    older = ""
    if len(rows) > max_lines:
        masters = master_entries(p)
        if masters:
            older = "Older chat files:\n" + "\n".join(m.get("line", "") for m in masters[-40:]) + "\n"
    return ("[EARLIER IN THIS CHAT — left out of view to fit the model; nothing was "
            "summarized] These exchanges are no longer in view; each line is a bookmark "
            "written as it happened. All of it is in this chat's files, word for word: "
            "recall query=words searches them, recall seq=N opens the exact spot. Do not "
            "guess a detail you don't see — recall it. When two things disagree, the "
            "newer one is true now.\n"
            + older + "Left out, oldest first:\n"
            + "\n".join(r.get("line", "") for r in rows[-max_lines:]))


# ---------------------------------------------------------- index lines --
def _text(rec: dict) -> str:
    c = rec.get("content")
    if isinstance(c, list):
        c = " ".join(p.get("text", "") for p in c if isinstance(p, dict))
    return str(c or "")


def _words(s: str, n: int) -> str:
    w = " ".join(str(s).split()).split(" ")
    return " ".join(w[:n]) + ("…" if len(w) > n else "")


def _tool_bit(call: dict) -> tuple[str, list[str]]:
    """'edit fs.py' / 'ran pytest' and the specific words it carries."""
    fn = call.get("function") or call
    name = str(fn.get("name") or call.get("name") or "")
    args = fn.get("arguments") or call.get("parsed_arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {}
    keys: list[str] = []
    what = ""
    if isinstance(args, dict):
        if args.get("path"):
            what = os.path.basename(str(args["path"]).rstrip("/\\")) or str(args["path"])
            keys.append(what)
        elif args.get("cmd"):
            parts = str(args["cmd"]).split()
            what = " ".join(os.path.basename(p.strip('"')) for p in parts[:2])
            keys += [os.path.basename(p.strip('"')) for p in parts[:3]]
        elif args.get("pattern"):
            what = repr(str(args["pattern"])[:30])
            keys.append(str(args["pattern"])[:30])
        elif args.get("url"):
            what = re.sub(r"^https?://", "", str(args["url"]))[:40]
        elif args.get("name"):
            what = str(args["name"])[:30]
            keys.append(what)
    short = {"read_file": "read", "write_file": "wrote", "edit_file": "edit",
             "make_office_file": "made",
             "run_command": "ran", "search_files": "search", "list_files": "list",
             "web_crawl": "web", "web_search": "websearch", "process_start": "start"}.get(name, name)
    return (f"{short} {what}".strip(), keys)


_NAMEY = re.compile(r"\b(?:[A-Z][\w\-]*(?:\+[A-Z][\w\-]*)+|[A-Z][\w\-]{2,}|"
                    r"[\w\-]+\.(?:py|js|ts|tsx|md|json|toml|yml|yaml|txt|"
                    r"sh|ps1|go|rs|java|c|cpp|h|css|html|svelte|zip|pdf|db|jsonl)|"
                    r"\d+(?:[.,:/\-]\d+)*[a-zA-Z%]{0,3}|[a-z]+_[a-z_]+|"
                    # hyphenated names (zebra-module); a flag only when it
                    # stands alone (-x, --flag), never the tail of a word
                    r"[a-z][a-z0-9]*(?:-[a-z0-9]+)+|(?<![\w\-])--?[a-z][\w\-]+)\b")


def _specific(text: str, n: int = 8) -> list[str]:
    """The words that tell this moment apart: names, file names, numbers and
    dates, snake_case names, flags — not common words."""
    out = []
    for w in _NAMEY.findall(text or ""):
        if w.lower() in _STOP or len(w) < 2 or w in out:
            continue
        out.append(w)
        if len(out) >= n:
            break
    return out


_COMMON = set("""want need make made build built using used work works working change changed
going thing things there those these about after again could would should still really maybe
first later never always every think tell said says look looks help keep from tests test
please through instead going doing until while without within""".split())


def _content_words(text: str, n: int = 3) -> list[str]:
    """The plain words that carry a decision ('zips', 'repos') when it has no
    names or numbers."""
    out = []
    for w in re.findall(r"[a-zA-Z][a-zA-Z\-]{3,}", text or ""):
        lw = w.lower()
        if lw in _STOP or lw in _COMMON or lw in out:
            continue
        out.append(lw)
        if len(out) >= n:
            break
    return out


_ERR = re.compile(r"\b([A-Z][A-Za-z]+(?:Error|Exception))\b|\bexit(?:ed with)?(?: code)? ([1-9]\d*)\b")


def exchange_line(part: int, recs: list[dict]) -> dict | None:
    """One exchange (a user message to Aura's answer) → its index entry."""
    from .notes import is_users_words, users_words
    user = next((users_words(r) for r in recs if is_users_words(r)), "")
    if not user and not any(r.get("role") == "assistant" for r in recs):
        return None
    did: list[str] = []
    keys: list[str] = []
    errs: list[str] = []
    answer = ""
    calls: dict[str, tuple[int, dict]] = {}
    work: list[dict] = []
    for r in recs:
        if r.get("role") == "assistant":
            for c in r.get("tool_calls") or []:
                bit, k = _tool_bit(c)
                if bit and bit not in did:
                    did.append(bit)
                keys += k
                if c.get("id"):
                    calls[str(c["id"])] = (int(r.get("seq") or 0), c)
            t = _text(r)
            if t.strip() and not r.get("tool_calls"):
                answer = t
        elif r.get("role") == "tool":
            t = _text(r)[:3000]
            for m in _ERR.finditer(t):
                e = m.group(1) or f"exit {m.group(2)}"
                if e not in errs:
                    errs.append(e)
            seq_call = calls.get(str(r.get("tool_call_id") or ""))
            w = _work_fact(seq_call[1] if seq_call else {}, _text(r), int(r.get("seq") or 0))
            if w:
                work.append(w)
    seqs = [int(r.get("seq") or 0) for r in recs if r.get("seq")]
    # the exchange's time is when the person wrote; else its first message
    ts = next((float(r["ts"]) for r in recs if r.get("ts") and is_users_words(r)),
              next((float(r["ts"]) for r in recs if r.get("ts")), time.time()))
    said_words = list(dict.fromkeys(_specific(user) + _content_words(user, 6)))
    # Names from both sides: the person's and the answer's
    keys = keys + said_words + _answer_names(answer) + errs
    # The person's exact words in full. Pasted text is marked as a document,
    # not as something they said. The work is a code-made trace from the tool
    # results (files changed, commands with their exit, tests passed/failed),
    # each pointing to the real output (#seq) — reads and searches are left
    # out.
    row = {"part": part, "from": min(seqs) if seqs else 0, "to": max(seqs) if seqs else 0,
           "ts": round(ts, 3), "did": did[:8], "errs": errs[:3],
           "keys": list(dict.fromkeys(keys))[:24], "said": _typed_words(recs),
           "work": _render_work(work)}
    row["line"] = render_index_line(row)
    return row


_WRITES = {"write_file": "wrote", "edit_file": "edited", "notebook_edit": "edited",
           "make_office_file": "made",
           "create_file": "created", "apply_patch": "patched", "delete_file": "deleted",
           "move_file": "moved"}
_COMMANDS = ("run_command", "process_start", "run_code")
_TESTS = re.compile(r"\b(\d+)\s+(passed|failed|errors?)\b", re.I)
_EXIT = re.compile(r"\bexit(?:ed with)?(?: code)?[:= ]\s*(-?\d+)\b", re.I)


def _result_parts(result: str) -> tuple[bool, int | None, str]:
    """(failed, exit code, text) of a tool result. Aura's tools answer in JSON —
    a command {"ok": false, "exit_code": 1, "result": …}, code {"exit_code": …,
    "stdout": …, "stderr": …}, any failure {"status": "error", "error": …} — or
    in plain text."""
    text = str(result or "")
    d = None
    if text.lstrip().startswith("{"):
        try:
            d = json.loads(text)
        except ValueError:
            d = None
    code = None
    if isinstance(d, dict):
        failed = d.get("status") == "error" or d.get("ok") is False or bool(d.get("error"))
        code = d.get("exit_code")
        inner = d.get("result")
        if isinstance(inner, str) and inner.lstrip().startswith("{"):
            try:                               # The command tool's payload, inside its reply
                inner_d = json.loads(inner)
            except ValueError:
                inner_d = None
            if isinstance(inner_d, dict):
                d = {**{k: v for k, v in d.items() if k != "result"}, **inner_d}
                code = d.get("exit_code", code)
        body = "\n".join(str(d.get(k) or "") for k in ("result", "stdout", "stderr", "error", "output"))
    else:
        failed = bool(re.match(r"\s*(error|failed|refused|denied)\b", text, re.I))
        body = text
    if not isinstance(code, int):
        m = _EXIT.search(body)                 # "[exit 1]" inside a command's output
        code = int(m.group(1)) if m else None
    if isinstance(code, int) and code != 0:
        failed = True
    return bool(failed), code, body


def _work_fact(call: dict, result: str, seq: int) -> dict | None:
    """One plain fact about the work from a tool's call and its result, or None
    for reads, searches, listings and commands that only looked. Code only.
    """
    fn = call.get("function") or call
    name = str(fn.get("name") or call.get("name") or "")
    args = fn.get("arguments") or call.get("parsed_arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {}
    args = args if isinstance(args, dict) else {}
    failed, code, body = _result_parts(result)
    if name in _WRITES and args.get("path"):
        base = os.path.basename(str(args["path"]).rstrip("/\\")) or str(args["path"])
        return {"kind": "file", "verb": _WRITES[name], "what": base, "seq": seq,
                "failed": failed}
    if name in _COMMANDS:
        what = (" ".join(str(args.get("cmd") or "").split())[:60]
                or ("code (" + str(args.get("language") or "python") + ")"))
        tests = list(dict.fromkeys(f"{n} {w.lower()}" for n, w in _TESTS.findall(body)))[:3]
        if not failed and not tests:
            return None                       # Ran fine and tested nothing: it only looked
        return {"kind": "cmd", "what": what, "seq": seq, "failed": failed,
                "exit": code, "tests": tests}
    return None


def _render_work(facts: list[dict]) -> list[str]:
    """The work of one exchange as short lines, newest last: one line per file
    (how often, the last time) and per command (how often, how many failed, its
    LAST result) — a five-hour run keeps its newest work and every file, not
    only its first steps."""
    agg: dict = {}
    for f in facts:
        key = (f["kind"], f.get("verb", ""), f["what"])
        a = agg.setdefault(key, {"n": 0, "fails": 0})
        a["n"] += 1
        a["fails"] += bool(f["failed"])
        a["last"] = f
    out = []
    for (kind, verb, what), a in sorted(agg.items(), key=lambda kv: kv[1]["last"]["seq"]):
        last = a["last"]
        times = f" ×{a['n']}" if a["n"] > 1 else ""
        if kind == "file":
            out.append(f"{verb} {what}{times}" + (" (failed)" if last["failed"] else "")
                       + f" #{last['seq']}")
        else:
            res = ([f"exit {last['exit']}"] if last.get("exit") is not None else []) + last["tests"]
            out.append(f"ran {what}{times}"
                       + (f" ({a['fails']} failed)" if a["n"] > 1 and a["fails"] else "")
                       + " → " + (", ".join(res) or ("failed" if last["failed"] else "ok"))
                       + f" #{last['seq']}")
    return out


def _answer_names(answer: str, n: int = 8) -> list[str]:
    """Names from the answer (people, places, files, numbers) — not the
    capital that starts every sentence ("Noted.", "Sure,")."""
    body = re.sub(r"(^|[.!?:\n]\s*)[A-Z][\w\-']*", r"\1", answer or "")
    return _specific(body, n)


def _typed_words(recs: list[dict]) -> str:
    """The person's own words in this exchange, in full; pasted text is
    marked as a document (with its size), not as their words."""
    from .notes import is_users_words, users_words
    out = []
    for r in recs:
        if not is_users_words(r):
            continue
        w = str(users_words(r) or "")
        for chunk in r.get("pasted") or []:
            c = str(chunk).strip()
            if c and c in w:
                w = w.replace(c, f" [pasted from a document: {len(c)} characters] ")
        out.append(" ".join(w.split()))
    return " / ".join(x for x in out if x)


def render_index_line(r: dict) -> str:
    """One index line: code facts + (once indexed) the model's kind, about and
    subjects. Dates as real dates; the number is a pointer for recall."""
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(r.get("ts") or 0)))
    did = list(r.get("did") or [])
    return (f"p{r.get('part')} #{r.get('from')} {when}"
            + (f" | {r['kind']}" if r.get("kind") else "")
            + (f" | {r['about']}" if r.get("about") else
               # not indexed by the model yet: its code key words (names,
               # files, errors, numbers — not a copy of the message) until then
               " | (not indexed yet" + (f"; keys: {', '.join((r.get('keys') or [])[:8])}"
                                        if r.get("keys") else "") + ")")
            + (f" | subjects: {', '.join(r['subjects'])}" if r.get("subjects") else "")
            + (f" | did: {', '.join(did[:5])}" + (f" +{len(did) - 5}" if len(did) > 5 else "")
               if did else "")
            + (f" | ✗ {', '.join(r['errs'])}" if r.get("errs") else ""))


#: The index file is appended to by the chat (a new exchange) while the index
#: call, in the background, rewrites it with the model's lines: one lock, so
#: neither loses the other's write.
INDEX_LOCK = threading.RLock()


def write_index(chat_path: Path, rows: list[dict]) -> None:
    """Rewrite the chat's index (after the model indexed some lines)."""
    f = parts_dir(chat_path) / "index.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    with INDEX_LOCK:
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                       encoding="utf-8")
        os.replace(tmp, f)


def write_exchange(chat_path: Path, recs: list[dict]) -> dict | None:
    """The exchange's code-made line. In a long run it is written while the
    work goes on too (a file written, a command or test failing, before a
    compaction), then again when the exchange ends: the same
    exchange's line is replaced, never doubled."""
    e = exchange_line(current_part(chat_path), recs)
    if e:
        f = parts_dir(chat_path) / "index.jsonl"
        with INDEX_LOCK:
            rows = _read_jsonl(f)
            if rows and int(rows[-1].get("from") or 0) == int(e.get("from") or 0):
                write_index(chat_path, rows[:-1] + [e])
            else:
                _append(f, e)
    return e


def index_entries(chat_path: Path, part: int | None = None) -> list[dict]:
    with INDEX_LOCK:
        rows = _read_jsonl(parts_dir(chat_path) / "index.jsonl")
    return [r for r in rows if part is None or r.get("part") == part]


# -------------------------------------------------------------- stretches --
# A new work stretch starts after a break of over an hour.
STRETCH_GAP = 3600


def stretches(rows: list[dict]) -> list[list[dict]]:
    """The chat's exchanges cut into work stretches, oldest first."""
    out: list[list[dict]] = []
    last = None
    for r in sorted(rows, key=lambda x: (float(x.get("ts") or 0), int(x.get("from") or 0))):
        ts = float(r.get("ts") or 0)
        if not out or last is None or ts - last > STRETCH_GAP:
            out.append([])
        out[-1].append(r)
        last = ts
    return out


def _fmt(ts: float, f: str = "%d %b %Y %H:%M") -> str:
    return time.strftime(f, time.localtime(float(ts or 0))) if ts else "?"


def stretch_line(n: int, rows: list[dict], changed: set[int]) -> str:
    """One line for a work stretch: when, how many exchanges, its subjects,
    how many changed something earlier, files and tests — made by code from
    its exchange lines (the subjects are the index call's)."""
    a, b = float(rows[0].get("ts") or 0), float(rows[-1].get("ts") or 0)
    same_day = _fmt(a, "%Y%m%d") == _fmt(b, "%Y%m%d")
    when = _fmt(a) + "–" + (_fmt(b, "%H:%M") if same_day else _fmt(b))
    subj: Counter = Counter(x for r in rows for x in (r.get("subjects") or []))
    if not subj:
        subj = Counter(k.lower() for r in rows for k in (r.get("keys") or [])[:6]
                       if k.lower() not in _STOP)
    files = list(dict.fromkeys(w.split(" ")[1] for r in rows for w in (r.get("work") or [])
                               if w.split(" ")[0] in _WRITES.values() and len(w.split(" ")) > 1))
    tests = [w for r in rows for w in (r.get("work") or []) if re.search(r"\d+ (passed|failed)", w)]
    ch = sum(1 for r in rows if int(r.get("from") or 0) in changed)
    return (f"S{n} [{when}, {len(rows)} exchange{'s' if len(rows) != 1 else ''}, "
            f"#{rows[0].get('from')}–#{rows[-1].get('from')}]"
            + f" subjects: {', '.join(w for w, _c in subj.most_common(8)) or '(none)'}"
            + (f" | changes something earlier: {ch}" if ch else "")
            + (f" | files: {', '.join(files[:8])}" if files else "")
            + (f" | tests: {tests[-1].split(' #')[0]}" if tests else ""))


def map_line(r: dict, changes: list[dict]) -> str:
    """One exchange in the chat map: when, the person's own words, what it was
    about, what it changed, the work."""
    said = str(r.get("said") or "")
    about = str(r.get("about") or "")
    if about.startswith("("):
        about = ""                       # "(not indexed by the model …)": no news
    return (f"#{r.get('from')} [{_fmt(float(r.get('ts') or 0))}]"
            + (f' said: "{said}"' if said else "")
            + (f" | {about}" if about else "")
            + (f" | subjects: {', '.join(r['subjects'])}" if r.get("subjects") else "")
            + "".join(f" | changes #{c.get('seq')}" + (f" ({c['what']})" if c.get("what") else "")
                      for c in changes)
            + (f" | work: {'; '.join((r.get('work') or [])[-5:])}" if r.get("work") else ""))


def chat_map(chat_path: Path) -> tuple[str, dict[str, list[int]]]:
    """What the question call reads: one line per EARLIER work stretch, then every
    exchange of the current stretch (the latest context, in the person's own
    words). Returns (text, {"S3": [seq, …]}).

    The current stretch has no summary line: it is shown in full, and a line
    that changed with every message would break the reuse (cache) of all that
    follows it. What the person asked to forget is hidden.
    """
    p = Path(chat_path)
    rows = index_entries(p)      # The message being asked is not indexed yet
    if not rows:
        return "", {}
    from . import memory_links as ML
    changed = ML.changed_seqs(p)
    st = stretches(rows)
    ids = {f"S{i}": [int(r.get("from") or 0) for r in s] for i, s in enumerate(st, start=1)}
    older = [stretch_line(i, s, changed) for i, s in enumerate(st[:-1], start=1)]
    current = [map_line(r, ML.earlier_of(p, int(r.get("from") or 0))) for r in st[-1]]
    head_old = "Earlier work stretches (a new one starts after a break of over an hour), oldest first:"
    head_cur = f"The current stretch, S{len(st)}, exchange by exchange:"
    lines = ([head_old] + older if older else []) + [head_cur] + current
    return hide_forgotten(p, "\n".join(lines)), ids


def index_bookmarks(chat_path: Path, task: str = "") -> list[dict]:
    """Every exchange of the whole chat as a bookmark row for the prune:
    {ordinal, line, hit} — ordinal 1 = oldest exchange; hit = the bookmark
    shares keyword stems with the task (code-made pre-judgment)."""
    task_words = set(_content_words(task or "", 200))
    out: list[dict] = []
    for r in index_entries(chat_path):
        line = r.get("line") or ""
        # The line, its code key words and the model's subjects.
        words = set(_content_words(" ".join(r.get("keys") or []) + " "
                                   + " ".join(r.get("subjects") or []) + " "
                                   + str(r.get("about") or ""), 200))
        # A hit: shares a third of the TASK's words
        out.append({"ordinal": len(out) + 1, "line": line,
                    "hit": bool(task_words & words)
                    and len(task_words & words) >= max(1, len(task_words) // 3)})
    return out


def master_entries(chat_path: Path) -> list[dict]:
    return _read_jsonl(parts_dir(chat_path) / "master.jsonl")


def _master_line(chat_path: Path, part: int, recs: list[dict]) -> dict:
    rows = index_entries(chat_path, part)
    words: Counter = Counter()
    for r in rows:
        for k in r.get("keys") or []:
            if k.lower() not in _STOP:
                words[k] += 1
    # The part's dates are the chat's own time: when the person wrote, not when
    # Aura stamped a record or a note
    from .notes import is_users_words
    ts = ([float(r["ts"]) for r in recs if r.get("ts") and not r.get("record")
           and r.get("role") == "user" and is_users_words(r)]
          or [float(r["ts"]) for r in recs if r.get("ts") and not r.get("record")
              and r.get("role") in ("user", "assistant")]
          or [float(r["ts"]) for r in recs if r.get("ts")])
    seqs = [int(r["seq"]) for r in recs if r.get("seq")]
    decisions = [_words(r.get("user", ""), 10) for r in rows if r.get("decision")]
    a = time.strftime("%Y-%m-%d", time.localtime(min(ts))) if ts else "?"
    b = time.strftime("%Y-%m-%d", time.localtime(max(ts))) if ts else "?"
    subj: Counter = Counter(x for r in rows for x in (r.get("subjects") or []))
    topics = [w for w, _ in subj.most_common(7)] or [w for w, _ in words.most_common(7)]
    dec: list = []
    # keyword-only: no text from the part (a bookmark that reads like an
    # answer stops the model from looking it up)
    line = (f"[p{part} {a}" + (f"→{b}" if b != a else "") + ": "
            + ", ".join(topics or ["(no keywords)"])
            + (f" · DECISION {', '.join(dec)}" if dec else "") + "]")
    return {"part": part, "file": f"part-{part:04d}.jsonl",
            "from": min(seqs) if seqs else 0, "to": max(seqs) if seqs else 0,
            "from_ts": min(ts) if ts else 0, "to_ts": max(ts) if ts else 0,
            "exchanges": len(rows), "topics": topics, "line": line}


# --------------------------------------------------------------- rolling --
def should_roll(chat_path: Path, part_tokens: int | None = None) -> bool:
    return head_tokens(chat_path) >= (part_tokens or PART_TOKENS)


def roll(chat_path: Path) -> dict:
    """Move the current part into the parts folder, unchanged, and write its
    master line. Returns {part, file, master} — the caller (Session.roll_part)
    starts the new current part."""
    p = Path(chat_path)
    n = current_part(p)
    d = parts_dir(p)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"part-{n:04d}.jsonl"
    recs = _read_jsonl(p)
    os.replace(p, dest)
    m = _master_line(p, n, recs)
    _append(d / "master.jsonl", m)
    return {"part": n, "file": dest, "master": m}


def start_note(chat_path: Path, finished_part: int) -> str:
    """The code-made note a new part starts with: what this is, where the
    rest is, and the end of the last part's index — no summary."""
    rows = index_entries(chat_path, finished_part)
    tail = rows[-4:]
    masters = master_entries(chat_path)
    return ("[CHAT PART %d — this chat continues] Parts 1-%d are on disk, unchanged and "
            "searchable; these bookmarks list what is in them. Everything the user told you "
            "earlier in this chat — about themselves, their plans, choices and work — is in "
            "those parts, not in the project's files. Do not guess a detail you do not have "
            "here, and do not assume an older fact still holds: recall it first (recall "
            "query=words searches every exchange word for word; seq=N opens the exact spot). "
            "When two things disagree, the newest wins.\n"
            % (finished_part + 1, finished_part)
            + ("\n".join(m.get("line", "") for m in masters[-40:]) + "\n" if masters else "")
            + (f"Last moments of part {finished_part}:\n" + "\n".join("  " + r["line"] for r in tail)
               if tail else ""))


# ---------------------------------------------------------------- recall --
def _render(recs: list[dict]) -> str:
    from .notes import is_note
    out = []
    for r in recs:
        role = r.get("role")
        if r.get("record") or not role:
            continue
        if role == "user" and is_note(r):
            continue
        t = _text(r)
        tag = f"#{r.get('seq')} {time.strftime('%Y-%m-%d %H:%M', time.localtime(float(r.get('ts') or 0)))}"
        if role == "assistant" and r.get("tool_calls"):
            calls = ", ".join(_tool_bit(c)[0] for c in r["tool_calls"])
            out.append(f"{tag} aura → {calls}" + (f": {t[:300]}" if t.strip() else ""))
        elif role == "tool":
            out.append(f"{tag} result: {t[:600]}")
        else:
            who = "you" if role == "user" else "aura"
            out.append(f"{tag} {who}: {t[:1500]}")
    return "\n".join(out)


def _word_set(text: str) -> set[str]:
    return set(re.findall(r"[\w.\-]+", text.lower()))


def _has_word(words: set[str], w: str) -> bool:
    """A whole word, with the plain plural either way (cup / cups)."""
    return (w in words or w + "s" in words or w + "es" in words
            or (len(w) > 3 and w.endswith("s") and w[:-1] in words))


def _snippet(text: str, got: list[str], width: int = 110) -> str:
    """The words around the first hit, so the line shows why it matched."""
    low = text.lower()
    found = [m for m in (re.search(r"\b" + re.escape(w), low) for w in got) if m]
    if not found:
        return ""
    at = min(found, key=lambda m: m.start())
    a, b = max(0, at.start() - width), min(len(text), at.end() + width)
    return " ".join(text[a:b].split())


def _exchange_text(p: Path, rows: list[dict], roles=("user", "assistant")) -> dict[int, str]:
    """Each indexed exchange's own words (by default the user's and the answers,
    never tool output), read from the part files: {from_seq: text}."""
    spans = sorted((int(r.get("from") or 0), int(r.get("to") or 0)) for r in rows)
    if not spans:
        return {}
    starts = [a for a, _b in spans]
    out: dict[int, list[str]] = {}
    for f in part_files(p) + [p]:
        for rec in _read_jsonl(f):
            if rec.get("record") or rec.get("carried") or rec.get("role") not in roles:
                continue
            if rec.get("role") == "user" and rec.get("by") not in (None, "user"):
                continue                       # Aura's own notes are not the user's words
            s = int(rec.get("seq") or 0)
            i = bisect.bisect_right(starts, s) - 1
            if i >= 0 and s <= spans[i][1]:
                t = _text(rec)
                if t:
                    out.setdefault(spans[i][0], []).append(t)
    return {k: "\n".join(v) for k, v in out.items()}


def _hidden_words(chat_path: Path) -> list[str]:
    """The specific words of what the user asked to forget (names, numbers),
    kept only so quotes from the chat can hide them."""
    out: list[str] = []
    for ev in _read_jsonl(_decisions_file(Path(chat_path))):
        out += [w for w in ev.get("hide") or [] if len(w) > 2]
    try:
        from .forget_list import hidden_words
        out += hidden_words(chat_path)      # Forgotten in this chat (forget_list.py)
    except Exception:                       # noqa: BLE001
        pass
    return list(dict.fromkeys(out))


def hide_pattern(words: list[str]):
    """One regex for everything the person asked to forget, or None. A word
    is matched whole; a phrase also with a few small words in between."""
    alts = []
    for w in sorted(set(words), key=len, reverse=True):
        every = re.findall(r"[\w'\-]+", w)
        toks = [t for t in every if t.lower() not in _STOP or len(every) == 1]
        if not toks:
            continue
        if len(every) > 1 and len(toks) < 2:
            # "my job" must never shrink to "job" (that would hide the word
            # everywhere): a phrase of mostly small words is matched whole
            alts.append(r"\b" + r"\W+".join(re.escape(t) for t in every) + r"\b")
        elif len(toks) == 1:
            alts.append(r"\b" + re.escape(toks[0]) + r"(?:'s|s)?\b")
        else:
            gap = r"\W+(?:[\w']+\W+){0,2}?"
            alts.append(r"\b" + gap.join(re.escape(t) for t in toks) + r"(?:'s|s)?\b")
    return re.compile("|".join(alts), re.I) if alts else None


def hide_forgotten(chat_path: Path, text: str) -> str:
    pat = hide_pattern(_hidden_words(chat_path))
    return pat.sub("[forgotten]", text) if pat else text


def recall(chat_path: Path, args: dict) -> str:
    """No args: the master index and the current part's latest index lines.
    part=N: that part's index. seq=X: the exact spot (window messages around
    it) from the files. query=: index lines that match, newest first."""
    body = _recall(chat_path, args)
    gone = [i for i in decisions_state(Path(chat_path))
            if i.get("kind") == "forget" and i["status"] == "active"]
    if gone and (args.get("seq") not in (None, "") or args.get("query")):
        # the chat still holds what the user asked to forget, word for word:
        # its names are hidden, and the model is told why
        body = ("The user asked to forget: " + "; ".join(_words(i["text"].split(" — ")[0], 12)
                                                         for i in gone)
                + " — do not use or repeat it; its names show as [forgotten] below.\n"
                + hide_forgotten(chat_path, body))
    return body


EXACT_COPY = ('Asked to repeat something word for word? Copy it exactly, inside a code block: no added quote marks (>), no new line breaks, nothing reworded.')


def _recall(chat_path: Path, args: dict) -> str:
    p = Path(chat_path)
    cur = current_part(p)
    if args.get("seq") not in (None, ""):
        seq = int(args["seq"])
        window = max(1, min(int(args.get("window") or 6), 30))
        recs = []
        for f in part_files(p) + [p]:
            rows = [r for r in _read_jsonl(f) if r.get("seq")]
            if rows and rows[0]["seq"] - window <= seq <= rows[-1]["seq"] + window:
                recs += rows
        recs = [r for r in recs if seq - window <= int(r.get("seq") or 0) <= seq + window]
        body = _render(recs)
        if len(body) > RECALL_MAX_CHARS:
            body = body[:RECALL_MAX_CHARS] + "\n[… cut — ask a smaller window]"
        return (body + "\n[" + EXACT_COPY + "]") if body else f"nothing at #{seq} in this chat"
    if args.get("query"):
        q = list(dict.fromkeys(w.lower() for w in re.findall(r"[\w.\-]+", str(args["query"]))
                               if w.lower() not in _STOP))
        # every exchange is matched on its index line AND its full words in
        # the part files (a fact deep in a long message has no index word);
        # a word few exchanges have counts for more than a common one
        rows = index_entries(p)
        text = _exchange_text(p, rows)
        hits = []
        for r in rows:
            hay = (r.get("line", "") + " " + " ".join(r.get("keys") or []) + " "
                   + r.get("user", "")).lower()
            full = text.get(int(r.get("from") or 0), "")
            words = _word_set(full)
            got = [w for w in q if w in hay or _has_word(words, w)]
            if got:
                hits.append((r, got, full))
        df = Counter(w for _r, got, _f in hits for w in got)
        n = max(1, len(rows))
        scored = [(sum(math.log(1 + n / df[w]) for w in got), r.get("ts", 0), r, _snippet(full, got))
                  for r, got, full in hits]
        scored.sort(key=lambda x: (-round(x[0], 3), -x[1]))
        # the exchange in progress has no index line yet: its messages are
        # searched as they are, so what was just said is found too
        last = max((int(r.get("to") or 0) for r in index_entries(p, cur)), default=0)
        live = []
        for r in _read_jsonl(p):
            if r.get("record") or int(r.get("seq") or 0) <= last or r.get("carried"):
                continue
            t = _text(r).lower()
            if t and sum(1 for w in q if w in t):
                live.append(f"#{r.get('seq')} (now, {r.get('role')}): {_words(_text(r), 18)}")
        if not scored and not live:
            return (f"nothing in this chat matches {args['query']!r} — try other words "
                    "(a synonym, a name, a number) before saying it was never mentioned")
        return (("exchanges that match, best first (recall seq=N for the exact spot; when "
                 "they disagree, the newest wins):\n"
                 + "\n".join(r["line"] + (f"\n    …{snip}…" if snip else "")
                             for _s, _t, r, snip in scored[:10]) if scored else "")
                + (("\n" if scored else "") + "in this exchange so far:\n" + "\n".join(live[-8:])
                   if live else ""))
    if args.get("part") not in (None, ""):
        n = int(args["part"])
        rows = index_entries(p, n)
        return (f"part {n}" + (" (current)" if n == cur else "") + f" — {len(rows)} exchanges:\n"
                + "\n".join(r["line"] for r in rows)) if rows else f"no index for part {n}"
    masters = master_entries(p)
    rows = index_entries(p, cur)[-15:]
    return ((f"this chat has {cur} part{'s' if cur != 1 else ''}; you work from part {cur}.\n")
            + ("\n".join(m.get("line", "") for m in masters) + "\n" if masters else "")
            + (f"part {cur} so far (latest):\n" + "\n".join(r["line"] for r in rows)
               if rows else ""))


# ----------------------------------------------------------------- tools --
def register(mediator, dispatch: dict) -> None:
    """recall: works on the chat the loop is running
    (mediator._history_session)."""
    from .mediator import BlastRadius, ToolSpec, Violation

    def _chat():
        s = getattr(mediator, "_history_session", None)
        if s is None or not getattr(s, "path", None):
            raise Violation("no chat is open — nothing to recall")
        return s

    def _recall(a):
        return recall(Path(_chat().path), a or {})

    mediator.register(ToolSpec("recall", BlastRadius.READ, lambda a: None), plan_safe=True)
    dispatch["recall"] = _recall


# ------------------------------------------------------------- decisions --
def _decisions_file(chat_path: Path) -> Path:
    return parts_dir(chat_path) / "decisions.jsonl"


def decisions_state(chat_path: Path) -> list[dict]:
    """Every decision with its state: active, or replaced (by, when)."""
    items: dict[str, dict] = {}
    for ev in _read_jsonl(_decisions_file(chat_path)):
        if ev.get("op") == "add":
            items[ev["id"]] = {**ev, "status": "active"}
        elif ev.get("op") == "replace" and ev.get("old") in items:
            old = items[ev["old"]]
            old.update(status="replaced", replaced_by=ev["id"], replaced_ts=ev.get("ts"))
            items[ev["id"]] = {**ev, "status": "active", "replaces": ev["old"]}
        elif ev.get("op") == "drop" and ev.get("id") in items:
            items[ev["id"]].update(status="dropped", replaced_ts=ev.get("ts"))
        elif ev.get("op") == "doubt" and ev.get("id") in items:
            # a later change may have made this untrue (knock-on); it stays,
            # marked, until a pass replaces or keeps it
            items[ev["id"]].setdefault("doubt", []).append(ev.get("because"))
    replaced = {k for k, v in items.items() if v["status"] != "active"}
    for v in items.values():
        v["check"] = [d for d in v.get("depends") or [] if d in replaced]
        v["doubt"] = [d for d in v.get("doubt") or [] if d in items and items[d]["status"] == "active"]
    return list(items.values())


# ---------------------------------------------------------- auto recall --
AUTO_RECALL_KEEP = 0.6        # A quote must score at least this share of the best match
AUTO_RECALL_WIDTH = 220       # Characters each side of the hit
_BM25_K1, _BM25_B = 1.2, 0.75


def _porter(w: str) -> str:
    """The Porter stemmer (M.F. Porter, "An algorithm for suffix stripping",
    1980) — the standard way a search treats work / working / worked and
    change / changes / changed as one word. Plain Python, no package."""
    if len(w) <= 2 or not w.isalpha():
        return w
    vowels = set("aeiou")

    def cons(s, i):
        c = s[i]
        if c in vowels:
            return False
        if c == "y":
            return i == 0 or not cons(s, i - 1)
        return True

    def m(s):                                  # Number of vowel-consonant runs
        n, i, L = 0, 0, len(s)
        while i < L and cons(s, i):
            i += 1
        while i < L:
            while i < L and not cons(s, i):
                i += 1
            if i >= L:
                break
            n += 1
            while i < L and cons(s, i):
                i += 1
        return n

    def has_v(s):
        return any(not cons(s, i) for i in range(len(s)))

    def dbl(s):
        return len(s) >= 2 and s[-1] == s[-2] and cons(s, len(s) - 1)

    def cvc(s):
        return (len(s) >= 3 and cons(s, len(s) - 3) and not cons(s, len(s) - 2)
                and cons(s, len(s) - 1) and s[-1] not in "wxy")

    def rep(s, suf, new, cond):
        if s.endswith(suf):
            stem = s[:-len(suf)] if suf else s
            return (stem + new if cond(stem) else s), True
        return s, False

    # step 1a
    if w.endswith("sses"):
        w = w[:-2]
    elif w.endswith("ies"):
        w = w[:-2]
    elif w.endswith("ss"):
        pass
    elif w.endswith("s"):
        w = w[:-1]
    # step 1b
    again = False
    if w.endswith("eed"):
        if m(w[:-3]) > 0:
            w = w[:-1]
    elif w.endswith("ed") and has_v(w[:-2]):
        w, again = w[:-2], True
    elif w.endswith("ing") and has_v(w[:-3]):
        w, again = w[:-3], True
    if again:
        if w.endswith(("at", "bl", "iz")):
            w += "e"
        elif dbl(w) and w[-1] not in "lsz":
            w = w[:-1]
        elif m(w) == 1 and cvc(w):
            w += "e"
    # step 1c
    if w.endswith("y") and has_v(w[:-1]):
        w = w[:-1] + "i"
    # step 2
    for suf, new in (("ational", "ate"), ("tional", "tion"), ("enci", "ence"), ("anci", "ance"),
                     ("izer", "ize"), ("abli", "able"), ("alli", "al"), ("entli", "ent"),
                     ("eli", "e"), ("ousli", "ous"), ("ization", "ize"), ("ation", "ate"),
                     ("ator", "ate"), ("alism", "al"), ("iveness", "ive"), ("fulness", "ful"),
                     ("ousness", "ous"), ("aliti", "al"), ("iviti", "ive"), ("biliti", "ble")):
        if w.endswith(suf):
            w, _ = rep(w, suf, new, lambda s: m(s) > 0)
            break
    # step 3
    for suf, new in (("icate", "ic"), ("ative", ""), ("alize", "al"), ("iciti", "ic"),
                     ("ical", "ic"), ("ful", ""), ("ness", "")):
        if w.endswith(suf):
            w, _ = rep(w, suf, new, lambda s: m(s) > 0)
            break
    # step 4
    for suf in ("al", "ance", "ence", "er", "ic", "able", "ible", "ant", "ement", "ment",
                "ent", "ion", "ou", "ism", "ate", "iti", "ous", "ive", "ize"):
        if w.endswith(suf):
            stem = w[:-len(suf)]
            if suf == "ion":
                if m(stem) > 1 and stem.endswith(("s", "t")):
                    w = stem
            elif m(stem) > 1:
                w = stem
            break
    # step 5
    if w.endswith("e"):
        stem = w[:-1]
        if m(stem) > 1 or (m(stem) == 1 and not cvc(stem)):
            w = stem
    if m(w) > 1 and dbl(w) and w.endswith("l"):
        w = w[:-1]
    return w


def _stem(w: str) -> str:
    """One word form for every form of a word (Porter): working → work,
    changes / changed → chang, configuration → configur. A trailing full stop
    or dash from the question ("friday.") is dropped first."""
    return _porter(w.strip(".-"))


#: A word matches a longer word it starts ("config" → "configuration") —
#: only from 5 letters, so short words ("art" / "article") never do.
PREFIX_MIN = 5


def _same_word(a: str, b: str) -> bool:
    return a == b or (min(len(a), len(b)) >= PREFIX_MIN and (a.startswith(b) or b.startswith(a)))


def _terms(text: str) -> list[str]:
    """The words a search counts: no filler, no bare numbers, plurals folded.
    Only the plain filler list (_STOP) is skipped — words like test, build,
    work, change carry meaning in a search (_COMMON is for index key words only)."""
    return [_stem(w) for w in re.findall(r"[\w\-]+", (text or "").lower())
            if len(w) > 2 and w not in _STOP and not w.isdigit()]


def _score_exchanges(p: Path, q: list[str], rows: list[dict],
                     roles=("user", "assistant")) -> list[tuple]:
    """(score, ts, row, text, words) for every exchange that really matches the
    query, best first. a word few exchanges have counts more, a word said again
    counts a little more, a long exchange doesn't win by being long. A real
    match is two of the query's words, or one rare one (in at most two
    exchanges) — never one common word alone.
    """
    text = _exchange_text(p, rows, roles)
    stems = {w: _stem(w) for w in q}
    docs = []
    for r in rows:
        full = text.get(int(r.get("from") or 0), "")
        # the model's index (what it was about, its subjects) finds an
        # exchange by meaning even when the words differ ("location" ->
        # "I moved to Delhi")
        extra = " ".join([r.get("line", "") if "assistant" in roles else "", r.get("user", ""),
                          r.get("about", "")] + list(r.get("subjects") or []))
        t = _terms(full + " " + extra)
        if t:
            docs.append((r, full, t))
    if not docs:
        return []
    n = len(docs)
    avg = sum(len(t) for _r, _f, t in docs) / n
    # every word form in the chat that is the same word as a query word
    # (same stem, or one starts the other: config / configuration)
    vocab = {x for _r, _f, t in docs for x in t}
    forms = {s: {x for x in vocab if _same_word(s, x)} for s in set(stems.values())}
    df: Counter = Counter()
    for _r, _f, t in docs:
        ts = set(t)
        df.update(s for s, fs in forms.items() if fs & ts)
    out = []
    for r, full, t in docs:
        tf0 = Counter(t)
        tf = {s: sum(tf0[x] for x in fs) for s, fs in forms.items()}
        got = [w for w in q if tf.get(stems[w])]
        if not got:
            continue
        score = 0.0
        for w in got:
            s = stems[w]
            idf = math.log(1 + (n - df[s] + 0.5) / (df[s] + 0.5))
            score += idf * tf[s] * (_BM25_K1 + 1) / (
                tf[s] + _BM25_K1 * (1 - _BM25_B + _BM25_B * len(t) / avg))
        if len({stems[w] for w in got}) >= 2 or any(df[stems[w]] <= 2 for w in got):
            out.append((score, r.get("ts", 0), r, full, got))
    out.sort(key=lambda x: (-round(x[0], 3), -x[1]))
    return out


def auto_recall(chat_path: Path, message: str) -> str:
    """Before Aura answers: the earlier exchanges that bear on the message,
    quoted with their dates, each with the later ones that change it — so the
    model sees what was said before without having to think of searching."""
    about_aura, items = auto_recall_items(chat_path, message)
    return render_found(about_aura, items)


def _item(p: Path, r: dict, full: str, got: list[str], in_view: bool) -> dict:
    ts = float(r.get("ts") or 0)
    if in_view:                               # In front of the model: point, don't quote twice
        snip = " ".join(full.split())[:160]
    else:
        snip = (_snippet(full, got, AUTO_RECALL_WIDTH) if got else "") \
            or " ".join(full.split())[:2 * AUTO_RECALL_WIDTH]
    return {"ts": ts, "when": time.strftime("%d %b %Y", time.localtime(ts)),
            "part": r.get("part"), "seq": int(r.get("from") or 0), "chat": p.stem,
            "snip": hide_forgotten(p, snip), "in_view": in_view}


def _other_chat(p: Path, chat: str) -> Path:
    return p if chat == p.stem else p.with_name(chat + ".jsonl")


def view_key(text) -> str:
    """How a message is recognised in the model's view: its first words."""
    return " ".join(str(text or "").split())[:200].lower()


def view_keys(messages: list[dict]) -> set[str]:
    """The person's own messages that are in front of the model in this call."""
    from .notes import is_users_words, users_words
    return {view_key(users_words(m)) for m in messages or [] if is_users_words(m)}


def _user_texts(p: Path, rows: list[dict]) -> dict[int, list[str]]:
    """Each exchange's own messages from the person, one by one: {from_seq: [text, …]}."""
    from .notes import is_users_words, users_words
    spans = sorted((int(r.get("from") or 0), int(r.get("to") or 0)) for r in rows)
    starts = [a for a, _b in spans]
    out: dict[int, list[str]] = {}
    if not spans:
        return out
    for f in part_files(p) + [p]:
        for rec in _read_jsonl(f):
            if rec.get("record") or rec.get("carried") or not is_users_words(rec):
                continue
            s = int(rec.get("seq") or 0)
            i = bisect.bisect_right(starts, s) - 1
            if i >= 0 and s <= spans[i][1]:
                out.setdefault(spans[i][0], []).append(str(users_words(rec) or ""))
    return out


def auto_recall_items(chat_path: Path, message: str, picks: dict | None = None,
                      in_view: set[str] | None = None) -> tuple[bool, list[dict]]:
    """(about Aura's own words?, [item, …]) — what memory shows for a message.

    1. Word search over EVERY exchange of the chat, the open file too. 2. The
    question call's picks are ADDED, never replace it: picks = {"seqs": [340,
    …], "stretches": [[seq, …], …]}; a stretch is searched inside with the same
    words. 3. Every found exchange brings the later exchanges that change it
    (memory_links: made when they were indexed), chains to the newest. 4. An
    exchange already in front of the model is shown only as part of such a
    pair, as a pointer. Without it (no call to look at): the open file counts
    as in view. Items come in groups (earlier first, then what changes it),
    groups in date order: {ts, when, part, seq, chat, snip, in_view, later_of?,
    what?}. No fixed count and no ceiling: only what scores close to the best
    match. Labels come only from links, never from shared words.
    """
    p = Path(chat_path)
    cur = current_part(p)
    rows = index_entries(p)
    if not rows:
        return False, []
    q = list(dict.fromkeys(w.lower() for w in re.findall(r"[\w.\-]+", message or "")
                           if len(w) > 2 and w.lower() not in _STOP))
    # the user's own words, not Aura's past answers: an old answer that was
    # wrong (or stale) would be quoted back as evidence and repeat itself.
    # Only a question about what Aura itself said looks at its answers.
    about_aura = bool(_ABOUT_AURA.search(message or ""))
    roles = ("user", "assistant") if about_aura else ("user",)

    def found(in_rows: list[dict]) -> list[tuple]:
        if not q or not in_rows:
            return []
        scored = _score_exchanges(p, q, in_rows, roles)
        if not about_aura:
            # an earlier asking of the same question is not evidence either
            scored = [s for s in scored if not _just_a_question(s[3])]
        # only what scores close to the best match — one, a few, or none
        return [s for s in scored if s[0] >= AUTO_RECALL_KEEP * scored[0][0]] if scored else []

    by_seq = {int(r.get("from") or 0): r for r in rows}
    hits: dict[int, list[str]] = {}
    for _s, _ts, r, _full, got in found(rows):
        hits[int(r.get("from") or 0)] = got
    picks = picks or {}
    for seq in picks.get("seqs") or []:
        if int(seq) in by_seq:
            hits.setdefault(int(seq), [])
    for st in picks.get("stretches") or []:
        inside = [by_seq[s] for s in st if s in by_seq]
        for _s, _ts, r, _full, got in found(inside):
            hits.setdefault(int(r.get("from") or 0), got)
    if not hits:
        return about_aura, []
    from . import memory_links as ML
    text = _exchange_text(p, [by_seq[s] for s in hits], roles)

    def seen(chat_p: Path, row: dict, texts: list[str] | None = None) -> bool:
        if chat_p != p:
            return False                      # Another chat is never in this call
        if in_view is None:
            return int(row.get("part") or 0) == cur
        texts = texts if texts is not None else _user_texts(p, [row]).get(int(row.get("from") or 0), [])
        return any(view_key(t) in in_view for t in texts if t.strip())
    mine = _user_texts(p, [by_seq[s] for s in hits]) if in_view is not None else {}
    groups: list[list[dict]] = []
    placed: set = set()
    for seq in sorted(hits, key=lambda s: float(by_seq[s].get("ts") or 0)):
        if (p.stem, seq) in placed:
            continue
        r = by_seq[seq]
        later = [x for x in ML.later_of(p, seq)
                 if (x.get("chat"), int(x.get("seq") or 0)) != (p.stem, seq)]
        visible = seen(p, r, mine.get(seq) if in_view is not None else None)
        if visible and not later:
            continue                          # In front of the model already, nothing linked
        group = [_item(p, r, text.get(seq, "") or str(r.get("said") or ""), hits[seq], visible)]
        placed.add((p.stem, seq))
        for x in later:
            key = (str(x.get("chat")), int(x.get("seq") or 0))
            if key in placed:
                continue
            op = _other_chat(p, key[0])
            orow = (by_seq.get(key[1]) if op == p else
                    next((y for y in index_entries(op) if int(y.get("from") or 0) == key[1]), None))
            if orow is None:
                continue
            otext = (_exchange_text(op, [orow], ("user",)).get(key[1], "")
                     or str(orow.get("said") or ""))
            it = _item(op, orow, otext, [], seen(op, orow))
            it.update(later_of=int(x.get("changes") or 0), what=x.get("what", ""))
            group.append(it)
            placed.add(key)
        groups.append(group)
    return about_aura, [it for g in groups for it in g]


def render_found(about_aura: bool, items: list[dict], chat: str = "") -> str:
    """The found exchanges as the model sees them: each earlier one with the
    later ones that change it right beside it, dated, in date order."""
    if not items:
        return ""
    lines = []
    for it in items:
        other = it.get("chat") and chat and it["chat"] != chat
        ref = (f"another chat ({it['chat']}) " if other else "") + f"#{it['seq']}"
        if it.get("later_of"):
            lines.append(f"  later [{it['when']}] {ref}, changes #{it['later_of']}"
                         + (f" ({it['what']})" if it.get("what") else "")
                         + (" — in the chat in front of you: " if it.get("in_view") else ": ")
                         + f"…{it['snip']}…")
        else:
            lines.append(f"- [{it['when']}] {ref}"
                         + (" — in the chat in front of you" if it.get("in_view") else "")
                         + f", {'the exchange' if about_aura else 'the user said'}: …{it['snip']}…")
    head = ("[EARLIER IN THIS CHAT — " + ("exchanges" if about_aura else "the person's own words")
            + " found for this message by code (quotes, not a summary), in date order. A "
            "'later … changes #N' line is a newer message that changes the one above it: the "
            "later one is what is true now. recall seq=N opens the full spot. Use them only "
            "if they bear on the message]")
    return head + "\n" + "\n".join(lines)


def link_pairs(about_aura: bool, items: list[dict], chat: str = "") -> str:
    """Only the earlier/later pairs among the found items — the final check's
    evidence. '' when nothing found is changed by a later message.
    """
    keep: list[dict] = []
    for i, it in enumerate(items):
        if it.get("later_of"):
            continue
        group = [it]
        for nxt in items[i + 1:]:
            if not nxt.get("later_of"):
                break
            group.append(nxt)
        if len(group) > 1:
            keep += group
    if not keep:
        return ""
    return ("[WHAT CHANGED — an earlier message and the later one(s) that change it, "
            "from this chat, in date order]\n"
            + render_found(about_aura, keep, chat).split("\n", 1)[1])


_ABOUT_AURA = re.compile(r"\byou\s+(?:\w+\s+)?(?:told|said|recommend\w*|suggest\w*|mention\w*|"
                         r"gave|listed|wrote|explain\w*|describ\w*|propos\w*|answer\w*)\b|"
                         r"\byour\s+(?:answer|advice|suggestion|recommendation|list)", re.I)


def _just_a_question(text: str) -> bool:
    """A message that only asks (short, with a '?'): repeating it tells nothing."""
    t = " ".join((text or "").split())
    return "?" in t and len(t) < 160


