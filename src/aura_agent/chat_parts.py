"""chat_parts.py — a long chat as a chain of parts, indexed as it is written.

A chat never gets re-squashed into summaries of summaries (that is how long
chats get poisoned: old, half-true lines pile up and look current). Instead:

  - the chat's file is the CURRENT part. When it holds about PART_TOKENS of
    chat, at the end of a finished exchange, it is moved into the chat's parts
    folder (<chat>.parts/part-0001.jsonl, …) unchanged, and a fresh current
    part starts with the chat's own records, a short code-made "where we are"
    note and the last exchange word for word. The model works only from the
    current part; older parts are opened only when something is needed.
  - every exchange gets ONE index line, written by code as it happens (no
    model call): when, what was asked, what was done (tools, files), errors,
    a decision mark, and where it is (part + seq). Short and specific: file
    names, error names and commands are what find the right spot.
  - every finished part gets ONE master line (dates, topics, decisions).
  - a small DECISIONS list per chat holds what is true now: a new decision
    REPLACES an old one (the old one stays, marked "replaced on <date> by"),
    and decisions that depended on a replaced one are flagged to check. It
    goes with every model call; each entry points to where it was said.
  - recall: master index → one part's index → the exact spot in the files.

Sizes and shapes, from the long-context and chat-memory research the design
was checked against: parts of ~24k tokens split by size at a finished
exchange — few coarse parts beat many topic-split ones, because every extra
bookmark makes the right one harder to pick; the always-visible part of the
index is KEYWORD-ONLY bookmarks (a bookmark with text in it makes the model
think it already knows and stop looking — it then guesses); keywords are the
SPECIFIC ones (file and error names, numbers, dates, proper names), which
decide whether the right part is found; and "don't guess — recall first".
Outdated facts are what that work leaves open: the decisions list (newest
wins, replaced ones marked, dependents flagged) covers it.
"""
from __future__ import annotations

import bisect
import json
import math
import os
import re
import time
from collections import Counter
from pathlib import Path

PART_TOKENS = 100_000         # A chat file holds about this much chat
CHARS_PER_TOKEN = 4
CARRY_TOKENS = 5_000          # The end of a closed part the next one starts with
DECISIONS_MAX_CHARS = 8_000   # The list sent with every call (~2k tokens)
RECALL_MAX_CHARS = 12_000     # What one recall of the exact spot gives back (~3k tokens)

_DECISION = re.compile(
    r"\b(from now on|never|always|don'?t|do not|stop (?:doing|making|using)|no more|"
    r"we decided|decided|instead of|use .{1,30} instead|must not|must|keep it|"
    r"switch to|change (?:it|that) to|from today)\b", re.I)
_STOP = set("""a an the and or but if then to of in on at for with from by is are was were be
been it its this that these those i you we they he she me my our your us them as so do does
did not no yes can could would should will just also into out up down over than there here what
which who how why when where all any some more most other such only own same too very s t now
let lets please ok okay""".split())


# ------------------------------------------------------------------ files --
def parts_dir(chat_path: Path) -> Path:
    p = Path(chat_path)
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
            "guess a detail you don't see — recall it. The decisions list shows what is "
            "true now (newest wins).\n"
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
    for r in recs:
        if r.get("role") == "assistant":
            for c in r.get("tool_calls") or []:
                bit, k = _tool_bit(c)
                if bit and bit not in did:
                    did.append(bit)
                keys += k
            t = _text(r)
            if t.strip() and not r.get("tool_calls"):
                answer = t
        elif r.get("role") == "tool":
            t = _text(r)[:3000]
            for m in _ERR.finditer(t):
                e = m.group(1) or f"exit {m.group(2)}"
                if e not in errs:
                    errs.append(e)
    seqs = [int(r.get("seq") or 0) for r in recs if r.get("seq")]
    ts = next((float(r["ts"]) for r in recs if r.get("ts")), time.time())
    said = list(dict.fromkeys(_specific(user) + _content_words(user, 6)))
    keys = keys + said + errs
    # Code writes only the facts (where, when, tools, errors); what the
    # exchange was about is written by the model when the chat is indexed
    # (memory_index.py) — no copy of the person's words here, the files have them
    row = {"part": part, "from": min(seqs) if seqs else 0, "to": max(seqs) if seqs else 0,
           "ts": round(ts, 3), "did": did[:8], "errs": errs[:3],
           "keys": list(dict.fromkeys(keys))[:16]}
    row["line"] = render_index_line(row)
    return row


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


def write_index(chat_path: Path, rows: list[dict]) -> None:
    """Rewrite the chat's index (after the model indexed some lines)."""
    f = parts_dir(chat_path) / "index.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                   encoding="utf-8")
    os.replace(tmp, f)


def write_exchange(chat_path: Path, recs: list[dict]) -> dict | None:
    e = exchange_line(current_part(chat_path), recs)
    if e:
        _append(parts_dir(chat_path) / "index.jsonl", e)
    return e


def index_entries(chat_path: Path, part: int | None = None) -> list[dict]:
    rows = _read_jsonl(parts_dir(chat_path) / "index.jsonl")
    return [r for r in rows if part is None or r.get("part") == part]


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
    ts = [float(r["ts"]) for r in recs if r.get("ts")]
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


def carry_records(chat_path: Path, budget: int = CARRY_TOKENS) -> list[dict]:
    """The end of the part that is about to close, word for word, to start the
    next one with: the user's messages and Aura's answers (no tool traffic),
    newest back to about `budget` tokens, always whole exchanges and at least
    the last one — so a new part never starts with the model knowing nothing."""
    from .notes import is_users_words
    recs = [r for r in _read_jsonl(Path(chat_path)) if not r.get("record")]
    talk = [r for r in recs if is_users_words(r) or (
        r.get("role") == "assistant" and not r.get("tool_calls") and _text(r).strip())]
    out: list[dict] = []
    used = 0
    for r in reversed(talk):
        cost = len(_text(r)) // CHARS_PER_TOKEN + 4
        if out and used + cost > budget and is_users_words(out[0]):
            break
        out.insert(0, r)
        used += cost
    while out and not is_users_words(out[0]):
        out.pop(0)                       # Start on the user's words
    return out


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
        from .cheatsheet import hidden_words
        out += hidden_words()               # Forgotten in the shared cheat sheet
    except Exception:                       # noqa: BLE001
        pass
    return list(dict.fromkeys(out))


def hide_pattern(words: list[str]):
    """One regex for everything the person asked to forget, or None. A word
    is matched whole; a phrase also with a few small words in between
    ("game night with neighbors" hides "game night with my neighbors")."""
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
    """recall + decisions: both work on the chat the loop is running
    (mediator._history_session)."""
    from .mediator import BlastRadius, ToolSpec, Violation

    def _chat():
        s = getattr(mediator, "_history_session", None)
        if s is None or not getattr(s, "path", None):
            raise Violation("no chat is open — nothing to recall")
        return s

    def _recall(a):
        return recall(Path(_chat().path), a or {})

    def _decisions(a):
        # the model's tool shows the shared "what is true now" list; it is kept
        # from the person's own words when the chat is indexed (memory_index.py),
        # not written by the model during work
        _chat()
        if str((a or {}).get("action") or "list").lower() != "list":
            return ("the 'what is true now' list is kept by Aura from the person's own "
                    "words when the chat is indexed — nothing to add by hand; "
                    "decisions(action='list') shows it")
        from .cheatsheet import everything
        return everything(max_chars=12_000) or "nothing recorded as true now yet"

    mediator.register(ToolSpec("recall", BlastRadius.READ, lambda a: None), plan_safe=True)
    dispatch["recall"] = _recall
    mediator.register(ToolSpec("decisions", BlastRadius.READ, lambda a: None), plan_safe=True)
    dispatch["decisions"] = _decisions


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


def decide(chat_path: Path, args: dict, seq: int = 0) -> str:
    action = str(args.get("action") or "list").lower()
    items = decisions_state(chat_path)
    if action not in ("add", "replace", "drop"):
        raise ValueError("decisions: action is list, add, replace or drop")
    known = {i["id"] for i in items}
    if action == "drop":
        did = str(args.get("id") or "")
        if did not in known:
            raise ValueError(f"no decision {did!r} — decisions(action='list') shows them")
        _append(_decisions_file(chat_path), {"op": "drop", "id": did, "ts": round(time.time(), 3)})
        return f"{did} dropped (kept in the record)"
    text = " ".join(str(args.get("text") or "").split())
    if not text:
        raise ValueError("decisions: give text — the decision in one line")
    deps = [d for d in (args.get("depends_on") or []) if d in known]
    nid = f"d{len(items) + 1}"
    ev = {"op": "add" if action == "add" else "replace", "id": nid, "text": text[:300],
          "ts": round(float(args.get("_ts") or time.time()), 3), "seq": seq, "depends": deps}
    if args.get("_kind"):
        ev["kind"] = args["_kind"]       # "fact" / "forget": written by the fact pass
    if args.get("_hide"):
        ev["hide"] = list(args["_hide"])  # Names to hide in quotes (never shown)
    if action == "replace":
        old = str(args.get("replaces") or "")
        if old not in known:
            raise ValueError(f"replace needs replaces=<id> of the decision it replaces "
                             f"(one of {', '.join(sorted(known)) or 'none yet'})")
        ev["old"] = old
    _append(_decisions_file(chat_path), ev)
    after = decisions_state(chat_path)
    flagged = [i["id"] for i in after if i["status"] == "active" and i["check"]]
    return (f"done: {nid} is recorded and active" + (f"; {ev['old']} is now marked replaced"
                                                     if action == "replace" else "")
            + ". It goes with every message from now on — nothing more to save or prove "
              "(no file, no finding needed)."
            + (f" Check these — they depend on a replaced decision: {', '.join(flagged)}"
               if flagged else ""))


def decisions_block(chat_path: Path, all_: bool = False,
                    max_chars: int | None = DECISIONS_MAX_CHARS) -> str:
    """The list as the model sees it, newest first (max_chars=None: all of it)."""
    items = decisions_state(chat_path)
    if not items:
        return ""
    show = items if all_ else [i for i in items if i["status"] == "active"]
    if not show:
        return ""
    # what the user asked to forget comes first: it overrides anything below
    # and anything found later in the chat
    show.sort(key=lambda i: (i.get("kind") != "forget", -float(i.get("ts") or 0)))
    by_id = {i["id"]: i for i in items}
    lines = []
    for i in show:
        when = time.strftime("%Y-%m-%d", time.localtime(float(i.get("ts") or 0)))
        if i.get("kind") == "forget" and i["status"] == "active":
            lines.append(f"- {i['id']} ({when}) FORGOTTEN: {i['text']}")
            continue
        text = i["text"]
        if i.get("doubt") and i["status"] == "active":
            # the warning comes first and the fact reads as the past: a model
            # skims the end of a line, not its tail notes
            why = "; ".join(_words(by_id[d]["text"], 12) for d in i["doubt"][:2])
            text = f"MAY BE OUTDATED (since: {why}) — {text}"
        s = (f"- {i['id']} ({when}{', #' + str(i['seq']) if i.get('seq') else ''}"
             f"{', fact' if i.get('kind') == 'fact' else ''}): {text}")
        if i.get("replaces"):
            old = by_id.get(i["replaces"], {})
            s += (f" [replaces {i['replaces']}: \"{_words(old.get('text', ''), 24)}\" — "
                  "no longer true]" if old.get("text") else f" [replaces {i['replaces']}]")
        if i["status"] != "active":
            s += (f" — REPLACED by {i.get('replaced_by')}" if i.get("replaced_by")
                  else " — dropped")
        if i.get("check"):
            s += f" ⚠ depends on {', '.join(i['check'])}, which was replaced — check it"
        lines.append(s)
    body = "\n".join(lines)
    if max_chars and len(body) > max_chars:
        body = body[:max_chars].rsplit("\n", 1)[0] + "\n- … older ones: decisions(action='list')"
    upto = facts_through(chat_path)
    age = (f" as of message #{upto['seq']} ({time.strftime('%Y-%m-%d', time.localtime(upto['ts']))})"
           if upto.get("seq") else "")
    return (f"[WHAT IS TRUE NOW in this chat{age} — facts and decisions about the user, "
            "newest first. These are CURRENT: answer from them and state them plainly as "
            "current. An entry that replaces another means the old one is no longer true — "
            "even if the user's message or an older quote still says it. The user's own "
            "'if … then …' rules are decisions they already made. Only an entry marked MAY BE "
            "OUTDATED is unsure: check the chat (recall) for what is current. "
            + ("Something said after that message wins over this list. " if age else "")
            + "Never use or repeat what is marked FORGOTTEN, even if the chat still has it. "
            + EXACT_COPY + "]\n" + body)


# ------------------------------------------------------ facts cursor --
def _facts_state_file(chat_path: Path) -> Path:
    return parts_dir(chat_path) / "facts_state.json"


def facts_through(chat_path: Path) -> dict:
    """{seq, ts}: the last message the fact pass has read (0 = none yet)."""
    try:
        return json.loads(_facts_state_file(chat_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"seq": 0, "ts": 0}


def set_facts_through(chat_path: Path, seq: int, ts: float) -> None:
    f = _facts_state_file(chat_path)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps({"seq": int(seq), "ts": float(ts)}), encoding="utf-8")
    os.replace(tmp, f)


# A user message that says something changed: the list is brought up to date
# now, not when the part closes (plain words for change, removal and forgetting)
_CHANGE = re.compile(
    r"\b(?:(?:i|we|i've|we've|i'm|we're|just|finally|have|has|had)\s+(?:\w+\s+)?"
    r"(?:switched|moved|relocated|quit|replaced|cancel+ed|changed|stopped|left|dropped|"
    r"swapped|migrated|upgraded|downgraded)|no longer|not any ?more|"
    r"(?:please\s+)?forget|don'?t (?:remember|keep|mention|bring up)|"
    r"(?:delete|remove|erase) (?:that|this|it|my|our|the)\b|"
    r"diagnosed|new (?:job|role|team|home|apartment|house|place|address|doctor|car|phone|"
    r"manager|position|school|partner)|from now on)\b", re.I)


def says_change(text: str) -> bool:
    return bool(_CHANGE.search(text or ""))


# ----------------------------------------------------------------- facts --
FACTS_INSTRUCTIONS = (
    "You keep the 'what is true now' list of a long chat between a user and their "
    "assistant. Read the user's messages that came after the list was last updated "
    "(dated, with #seq) and the current list, and say what to change in the list.\n"
    "Record lasting facts about the user and their work that a later answer could depend "
    "on: where they live and work, people, things they own or use, tools and settings, "
    "health, routines, schedules, plans, preferences, and decisions. Only the user's own "
    "situation: skip topics they merely asked about or researched, general knowledge, "
    "and what the assistant said.\n"
    "Above all catch CHANGES — also the ones the user never names. A later message often "
    "makes a listed entry false without mentioning it: moving house (neighbours, commute), "
    "a new job or shift (schedule, routines), a reinstall or wipe (files kept only "
    "locally), a new belief, diet or health condition, a new partner or a breakup. "
    "For each new message, go through the list and ask: is this entry still true after "
    "what the user just said? If not, REPLACE it with what is true now, plainly (\"works "
    "from home since the new job — no longer takes the morning train\", \"the weekly call "
    "is now at 6 p.m. local time, after the move\"). Never leave the old value listed as "
    "current next to its replacement.\n"
    "The user's own rules (\"if X changes, Y will be Z\") are decisions: keep the rule. "
    "When a later message shows X happened, REPLACE the entry for Y with Z as the "
    "current value and say why (\"eating out: none for now — the user's rule once the "
    "rent went up\"). A rule is never outdated because its own condition "
    "happened.\n"
    "\"affects\": only an entry about the SAME thing that the change may have made untrue "
    "when you cannot tell its new value. Not entries about other topics that merely "
    "happened around the same time. When unsure, leave it out.\n"
    "Forgetting: EVERY message that asks to forget, delete, remove or stop keeping "
    "something gets a \"forget\" change — also when no current entry holds it (the chat "
    "itself still does). Give the id of the entry if one is listed, and a short topic that "
    "does NOT contain the value (\"the user's former employer\", not the company name). "
    "If that forget request explicitly includes a specific value, also return it in "
    "\"hide\": [\"its exact spelling in that user message\"]. Use only the specific value, "
    "not a topic label or words you imagined; without a specific value, use []. "
    "This private hide list masks the value in later chat views. Never write the forgotten "
    "value into another entry, its text, or its topic.\n"
    "Keep the list short and lasting — about 40 entries at most: drop entries that were "
    "only passing (a trip that is over, a one-time purchase) or too small to matter. "
    "Each entry is one short plain line that stands on its own, with the specific names "
    "and numbers.")
FACTS_JSON = ('Answer with JSON only: {"changes": ['
              '{"action": "add", "text": "...", "seq": N, "affects": ["d4"]}, '
              '{"action": "replace", "replaces": "d3", "text": "...", "seq": N, "affects": []}, '
              '{"action": "forget", "id": "d7", "topic": "...", "seq": N, "hide": ["..."]}, '
              '{"action": "drop", "id": "d9"}]} — "seq" is the #seq of the message it comes '
              'from. {"changes": []} when nothing lasting was said.')
FACTS_MSG_CHARS = 1_500       # Each user message, as much as goes to the fact pass
FACTS_INPUT_CHARS = 60_000    # ~15k tokens: the most one fact pass reads
FACTS_MAX_CHANGES = 24


def forget_requests(chat_path: Path, when: dict[int, float]) -> list[tuple[int, str]]:
    """[(seq, words)] of the user's messages in this pass that ask to forget."""
    from .notes import is_users_words, users_words
    p = Path(chat_path)
    out = []
    lo = min(when) if when else 0
    for f in part_files(p) + [p]:
        for r in _read_jsonl(f):
            s = int(r.get("seq") or 0)
            if s in when and s >= lo and is_users_words(r):
                t = str(users_words(r) or "")
                if _FORGET.search(t):
                    out.append((s, t))
    return out


def facts_request(chat_path: Path) -> tuple[str, dict[int, float]]:
    """The text for the fact pass: the whole current list, then the user's
    messages after the last one a pass read (from the parts and the current
    part), dated. Returns (text, {seq: ts}); the caller moves the cursor to the
    last seq in it once the answer is applied."""
    from .notes import is_users_words, users_words
    p = Path(chat_path)
    after = int(facts_through(p).get("seq") or 0)
    lines, when, used = [], {}, 0
    full = False                            # The input budget is spent
    for f in part_files(p) + [p]:
        if full:
            break                          # Budget spent: stop the WHOLE scan
        rows = _read_jsonl(f)
        if rows and max((int(r.get("seq") or 0) for r in rows), default=0) <= after:
            continue
        for r in rows:
            s = int(r.get("seq") or 0)
            if s <= after or r.get("record") or r.get("carried") or not is_users_words(r):
                continue
            t = " ".join(str(users_words(r) or "").split())[:FACTS_MSG_CHARS]
            if not t:
                continue
            ts = float(r.get("ts") or 0)
            ln = f"#{s} {time.strftime('%Y-%m-%d %H:%M', time.localtime(ts))}: {t}"
            if used + len(ln) > FACTS_INPUT_CHARS:
                full = True
                break                      # The rest goes in the next pass
            lines.append(ln)
            when[s] = ts
            used += len(ln)
    current = decisions_block(p, all_=False, max_chars=None) or "(empty)"   # The whole list
    return ("CURRENT LIST:\n" + current + "\n\nTHE USER'S MESSAGES SINCE THE LIST WAS UPDATED:\n"
            + "\n".join(lines)), when


def apply_facts(chat_path: Path, reply: str, when: dict[int, float],
                asks_forget: list | None = None) -> list[str]:
    """Apply the fact pass's answer to the list; returns what was done.
    asks_forget: [(seq, words)] of the messages that ask to forget something
    (forget_requests), so none is lost if the model skips it."""
    asks_forget = asks_forget or []
    forget_by_seq = dict(asks_forget)
    m = re.search(r"\{.*\}", reply or "", re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    if not data.get("changes") and not m:
        # a model that answered with a plain list instead of JSON: each
        # "- line" is a fact to add (nothing replaced without an id)
        data = {"changes": [{"action": "add", "text": ln.strip()[1:].strip()}
                            for ln in (reply or "").splitlines()
                            if ln.strip().startswith(("-", "*", "•"))]}
    done = []
    last_ts = max(when.values()) if when else time.time()
    # Ordinary new facts must not crowd a user's forget request out of the batch.
    changes = sorted(data.get("changes") or [],
                     key=lambda c: not isinstance(c, dict)
                     or str(c.get("action") or "").lower() != "forget")
    for c in changes[:FACTS_MAX_CHANGES]:
        if not isinstance(c, dict):
            continue
        try:
            seq = int(c.get("seq") or 0)
        except (TypeError, ValueError):
            seq = 0
        ts = when.get(seq) or last_ts
        known = {i["id"]: i for i in decisions_state(chat_path)}
        act = str(c.get("action") or "add").lower()
        if act == "drop":
            try:
                decide(chat_path, {"action": "drop", "id": str(c.get("id") or "")})
                done.append("drop")
            except ValueError:
                pass
            continue
        if act == "forget":
            # the entry goes, and a FORGOTTEN line (topic only, never the
            # value) stays at the top of the list so it is not used again
            did = str(c.get("id") or "")
            hide: list[str] = []
            # Values supplied by the model must occur in the user's own forget
            # request.
            from .habit_line import check_forget
            supplied = c.get("hide")
            for value in supplied[:6] if isinstance(supplied, list) else []:
                if not isinstance(value, str) or not value.strip():
                    continue
                value = " ".join(value.split())
                if check_forget({"what": value}, [forget_by_seq.get(seq, "")]) is None:
                    hide.append(value)

            if did in known:
                # the names it held, to hide in quotes — not plain words that
                # start a sentence ("Works", "User")
                hide += [w for w in _specific(known[did]["text"], 8)
                        if w.lower() not in _STOP and w.lower() not in _COMMON
                        and w.lower() not in _PLAIN_CAPS][:6]
                if known[did]["status"] == "active":
                    _append(_decisions_file(chat_path), {"op": "drop", "id": did, "ts": round(ts, 3)})
            topic = " ".join(str(c.get("topic") or c.get("text") or "something the user named").split())
            decide(chat_path, {"action": "add", "text": f"{topic[:120]} — the user asked to forget "
                               "it: do not use, repeat or look it up", "_kind": "forget", "_ts": ts,
                               "_hide": list(dict.fromkeys(hide))[:6]}, seq if seq in when else 0)
            done.append("forget")
            continue
        if not str(c.get("text") or "").strip():
            continue
        args = {"action": "replace" if act == "replace" else "add",
                "text": c["text"], "replaces": c.get("replaces"), "_kind": "fact", "_ts": ts}
        try:
            decide(chat_path, args, seq if seq in when else 0)
        except ValueError:
            if args["action"] != "replace":
                continue
            args["action"] = "add"                    # An unknown id: keep the fact
            decide(chat_path, args, seq if seq in when else 0)
        done.append(args["action"])
        # knock-on: every entry this change could make untrue is marked
        nid = f"d{len(known) + 1}"
        for a in (c.get("affects") or [])[:12]:
            a = str(a)
            if a in known and a != c.get("replaces") and known[a]["status"] == "active":
                _append(_decisions_file(chat_path), {"op": "doubt", "id": a, "because": nid,
                                                     "ts": round(ts, 3)})
                done.append("doubt")
    # a request to forget is never lost: if the model gave no forget change
    # for a message that asks for one, the message itself is recorded as one
    if asks_forget and "forget" not in done:
        for s, words in asks_forget:
            decide(chat_path, {"action": "add", "text": f"what the user asked in #{s} "
                               f"(\"{_words(words, 16)}\") — the user asked to forget it: do not "
                               "use, repeat or look it up", "_kind": "forget",
                               "_ts": when.get(s) or last_ts}, s)
            done.append("forget")
    if when:
        s = max(when)
        set_facts_through(chat_path, s, when[s])
    return done


_FORGET = re.compile(r"\b(?:forget|don'?t (?:remember|keep|mention|bring up)|"
                     r"(?:delete|remove|erase) (?:that|this|it|my|our|the)\b|stop (?:keeping|remembering))",
                     re.I)


# ---------------------------------------------------------- auto recall --
AUTO_RECALL_HITS = 3
AUTO_RECALL_WIDTH = 220       # Characters each side of the hit (~1k tokens for 3 hits)


def _score_exchanges(p: Path, q: list[str], rows: list[dict],
                     roles=("user", "assistant")) -> list[tuple]:
    """(score, ts, row, text, words) for every exchange that has a query word in
    its words; a word few exchanges have counts more."""
    text = _exchange_text(p, rows, roles)
    hits = []
    for r in rows:
        # the model's index (what it was about, its subjects) finds an
        # exchange by meaning even when the words differ ("location" ->
        # "I moved to Delhi")
        hay = ((r.get("line", "") if "assistant" in roles else "") + " " + r.get("user", "")
               + " " + r.get("about", "") + " " + " ".join(r.get("subjects") or []))
        hay = hay.lower()
        full = text.get(int(r.get("from") or 0), "")
        words = _word_set(full)
        got = [w for w in q if w in hay or _has_word(words, w)]
        if got:
            hits.append((r, got, full))
    df = Counter(w for _r, got, _f in hits for w in got)
    n = max(1, len(rows))
    out = [(sum(math.log(1 + n / df[w]) for w in got), r.get("ts", 0), r, full, got)
           for r, got, full in hits]
    out.sort(key=lambda x: (-round(x[0], 3), -x[1]))
    return out


def auto_recall(chat_path: Path, message: str) -> str:
    """Before Aura answers a message in a chat with closed parts: the few
    earlier exchanges (outside the part in view) that share the most specific
    words with it, quoted — so the model sees what was said before without
    having to think of searching. Code only, no model call."""
    about_aura, items = auto_recall_items(chat_path, message)
    return render_found(about_aura, items)


def render_found(about_aura: bool, items: list[dict], labels: dict | None = None) -> str:
    """The found quotes as the model sees them. `labels` (from the labelling
    call, checked by code): {item number: "CHANGED by [06 Apr] '…'"} — only
    warnings; an item with no label is shown with its date only."""
    if not items:
        return ""
    lines = []
    for i, it in enumerate(items, 1):
        mark = f"   ({labels[i]})" if labels and labels.get(i) else ""
        lines.append(f"- [{it['when']}] p{it['part']} #{it['seq']}, "
                     f"{'the exchange' if about_aura else 'the user said'}: …{it['snip']}…{mark}")
    head = ("[EARLIER IN THIS CHAT — " + ("exchanges" if about_aura else "the user's own words")
            + " from closed parts that share words with the user's message, found by code "
            "(quotes, not a summary; oldest first). They are older than every message in "
            "front of you, and may be outdated: anything said later wins over them. ")
    if labels:
        head += ("Each was checked just now against the person's newer messages: CHANGED, "
                 "ENDED or UNCLEAR marks one a newer message replaced, ended or made uncertain. ")
    return (head + "recall seq=N opens the full spot. Use them only if they bear on the "
            "message]\n" + "\n".join(lines))


def recent_user_records(chat_path: Path, n: int = 15, max_chars: int = 6_000) -> list[dict]:
    """The person's last `n` messages in view — the open part and, after a roll,
    the end of the previous part — without the question being answered now.
    [{ts, text}], oldest first."""
    p = Path(chat_path)
    out: list[dict] = []
    files = [p] + list(reversed(part_files(p)))[:1]
    skipped_last = False
    for f in files:
        recs = [r for r in _read_jsonl(f)
                if r.get("role") == "user" and not r.get("record") and not r.get("carried")
                and r.get("by") in (None, "user") and str(r.get("content") or "").strip()]
        for r in reversed(recs):
            if not skipped_last:
                skipped_last = True                     # The question being answered now
                continue
            out.append({"ts": float(r.get("ts") or 0),
                        "text": hide_forgotten(p, " ".join(str(r.get("content")).split()))})
            if len(out) >= n or sum(len(x["text"]) for x in out) >= max_chars:
                return list(reversed(out))
    return list(reversed(out))


def auto_recall_items(chat_path: Path, message: str) -> tuple[bool, list[dict]]:
    """(about Aura's own words?, [{ts, when, part, seq, snip}, … oldest first])."""
    p = Path(chat_path)
    cur = current_part(p)
    if cur <= 1:
        return False, []
    q = list(dict.fromkeys(w.lower() for w in re.findall(r"[\w.\-]+", message or "")
                           if len(w) > 2 and w.lower() not in _STOP and w.lower() not in _COMMON))
    if not q:
        return False, []
    rows = [r for r in index_entries(p) if int(r.get("part") or 0) < cur]
    if not rows:
        return False, []
    # the user's own words, not Aura's past answers: an old answer that was
    # wrong (or stale) would be quoted back as evidence and repeat itself.
    # Only a question about what Aura itself said looks at its answers.
    about_aura = bool(_ABOUT_AURA.search(message or ""))
    roles = ("user", "assistant") if about_aura else ("user",)
    scored = _score_exchanges(p, q, rows, roles)
    if not about_aura:
        # an earlier asking of the same question is not evidence either
        scored = [s for s in scored if not _just_a_question(s[3])]
    # only real matches: more than one common-ish word, or one rare one
    floor = math.log(1 + len(rows) / max(1, len(rows) // 10))
    keep = [s for s in scored if s[0] >= floor][:AUTO_RECALL_HITS]
    items = []
    for _s, _ts, r, full, got in sorted(keep, key=lambda x: x[1]):   # Oldest first (code)
        snip = hide_forgotten(p, _snippet(full, got, AUTO_RECALL_WIDTH)
                              or " ".join(full.split())[:2 * AUTO_RECALL_WIDTH])
        ts = float(r.get("ts") or 0)
        items.append({"ts": ts, "when": time.strftime("%d %b %Y", time.localtime(ts)),
                      "part": r.get("part"), "seq": r.get("from"), "snip": snip})
    # no "latest" label from code: these come from closed parts only, and the
    # messages in view are newer than all of them (a label here once
    # outranked them). Labels, when on, come from the labelling call.
    return about_aura, items


def open_part_said(chat_path: Path, text: str, hits: int = 6, skip_last: bool = True,
                   min_hits: int = 2) -> str:
    """The user's own messages in the OPEN part (not indexed yet, newer than
    the cheat sheet) that share specific words with `text`, dated, oldest
    first. Code only. min_hits=1 with the classifier's topic words answers
    "does this chat already talk about this?" (one meaningful topic word is
    enough; a message's own words need two)."""
    q = {w.lower() for w in re.findall(r"[\w\-]+", text or "")
         if len(w) > 2 and w.lower() not in _STOP and w.lower() not in _COMMON}
    if not q:
        return ""
    recs = [r for r in _read_jsonl(Path(chat_path))
            if r.get("role") == "user" and not r.get("record") and not r.get("carried")
            and r.get("by") in (None, "user") and (r.get("content") or "").strip()]
    if skip_last and recs:
        recs = recs[:-1]                      # The question being answered now
    scored = []
    for r in recs:
        body = r.get("content") if isinstance(r.get("content"), str) else str(r.get("content"))
        words = {w.lower() for w in re.findall(r"[\w\-]+", body)}
        got = [w for w in q if _has_word(words, w)]
        if len(got) >= max(1, min_hits):
            scored.append((len(got), float(r.get("ts") or 0), body, got))
    if not scored:
        return ""
    keep = sorted(sorted(scored, key=lambda x: (-x[0], -x[1]))[:hits], key=lambda x: x[1])
    lines = []
    for _n, ts, body, got in keep:
        when = time.strftime("%d %b %Y", time.localtime(ts)) if ts else "?"
        snip = hide_forgotten(Path(chat_path), _snippet(body, got, AUTO_RECALL_WIDTH)
                              or " ".join(body.split())[:2 * AUTO_RECALL_WIDTH])
        lines.append(f"- [{when}] the user said: …{snip}…")
    return ("[IN THIS CHAT, NOT INDEXED YET — the user's own words from the open part that "
            "share words with the question or the draft, found by code, oldest first]\n"
            + "\n".join(lines))


_PLAIN_CAPS = set("""user users works worked goes went uses used lives lived has had owns
team plans likes prefers takes drives sees meets wants needs keeps says said currently now
recently previously formerly old new former""".split())

_ABOUT_AURA = re.compile(r"\byou\s+(?:\w+\s+)?(?:told|said|recommend\w*|suggest\w*|mention\w*|"
                         r"gave|listed|wrote|explain\w*|describ\w*|propos\w*|answer\w*)\b|"
                         r"\byour\s+(?:answer|advice|suggestion|recommendation|list)", re.I)


def _just_a_question(text: str) -> bool:
    """A message that only asks (short, with a '?'): repeating it tells nothing."""
    t = " ".join((text or "").split())
    return "?" in t and len(t) < 160


def premise_note(chat_path: Path, message: str) -> str:
    """The message assumes something this chat's list says is NO LONGER TRUE
    (it repeats the words of a replaced entry): a code-made note with what
    replaced it — so the answer follows what is true now, not the message."""
    words = set(_content_words(message or "", 200))
    if len(words) < 3:
        return ""
    items = decisions_state(chat_path)
    by_id = {i["id"]: i for i in items}
    out = []
    for i in items:
        if i.get("status") != "replaced" or not i.get("replaced_by"):
            continue
        old = set(_content_words(i.get("text", ""), 200))
        shared = words & old
        if len(shared) >= 3 and len(shared) >= 0.5 * max(1, len(old)):
            new = by_id.get(i["replaced_by"], {})
            when = time.strftime("%Y-%m-%d", time.localtime(float(i.get("replaced_ts") or 0)))
            out.append(f"- the message assumes: \"{_words(i.get('text', ''), 30)}\" — that is NO "
                       f"LONGER TRUE: since {when}: \"{_words(new.get('text', ''), 30)}\"")
    if not out:
        return ""
    return ("[CHECK THE MESSAGE — found by code] The user's message assumes something that "
            "changed in this chat. Answer from what is true now, and say plainly that it "
            "changed:\n" + "\n".join(out[:3]))


def facts_pending(chat_path: Path) -> bool:
    """Are raw messages waiting to be included in the current-fact list?

    This cheap check makes the phrase-based change detector an optimization,
    not a gate. It reads no model response and changes no memory files.
    """
    return bool(facts_request(Path(chat_path))[1])


def related_decisions(chat_path: Path, message: str) -> str:
    """Return a bounded, question-related view of the grounded fact graph.

    Existing ``replaces`` / ``depends`` links let recall carry the current
    value and its conditional rules together instead of returning only the
    strongest old word match. Exact sequence pointers let the answering model
    open the raw evidence on either side of a change. No history is deleted,
    rewritten, or included wholesale.
    """
    items = decisions_state(chat_path)
    if not items:
        return ""
    words = set(_content_words(message or "", 200))
    if len(words) < 3:
        return ""
    by_id = {item["id"]: item for item in items}
    scored: list[tuple[float, str]] = []
    for item in items:
        own = set(_content_words(item.get("text", ""), 200))
        shared = own & words
        if len(shared) >= 3 and len(shared) >= 0.5 * len(own):
            # Same overlap, shorter entry wins.
            score = (len(shared) / max(1, len(own))) * (12.0 / (12.0 + len(own)))
            scored.append((score, str(item["id"])))
    if not scored:
        return ""
    selected = {ident for _score, ident in sorted(
        scored, key=lambda entry: (-entry[0], entry[1]))[:3]}
    # Walk the whole related chain, not the unbounded fact list: old state ->
    # current replacement; either side -> conditions depending on that state.
    MAX_SELECTED = 8                       # Selection cap, tighter than display's 10
    changed = True
    while changed:
        changed = False
        for item in items:
            if len(selected) >= MAX_SELECTED:
                break
            ident = str(item["id"])
            rep = {str(item.get("replaced_by") or ""),
                   str(item.get("replaces") or "")} - {""}
            dep = set(str(x) for x in item.get("depends") or [])
            # In from EITHER side: a selected entry points at me (rp/rb), I
            # depend on a selected entry, or I'm selected with a selected
            # neighbour — all one test, since A ⊂ C.
            if (rep | dep) & selected:
                nearby = {ident} | rep | dep
                if not nearby.issubset(selected):
                    selected.update(nearby)
                    changed = True
    # Retain dependency chains even if a fan-out exceeds the display budget.
    related = [item for item in items if str(item["id"]) in selected][:10]
    if not related:
        return ""
    lines = []
    for item in related:
        state = ("current" if item.get("status") == "active"
                 else "replaced by " + str(item.get("replaced_by", "another entry")))
        links = []
        if item.get("depends"):
            links.append("depends on " + ", ".join(str(x) for x in item["depends"]))
        if item.get("replaces"):
            links.append("replaces " + str(item["replaces"]))
        check = item.get("check") or []
        if check:
            links.append("apply this rule using the current replacement for "
                         + ", ".join(str(x) for x in check))
        seq = int(item.get("seq") or 0)
        source = (f" Raw evidence: recall query='seq={seq} before=2 after=2'."
                  if seq > 0 else " No exact message location on this entry.")
        text = hide_forgotten(chat_path, str(item.get("text", "")))
        lines.append(f"- {item['id']} [{state}; seq={seq}; " + "; ".join(links)
                     + f"]: {text}{source}")
    return ("[RELATED QUESTION EVIDENCE — found by code] These are only facts linked "
            "to the question's old/current state. Trust the current replacement over "
            "an older quote. When a conditional rule points at a replaced root, apply "
            "the rule to the replacement rather than repeating the old value or merely "
            "flagging uncertainty. Check the exact raw messages before guessing."
            + ("\n" if lines else "") + "\n".join(lines))
