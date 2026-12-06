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


def render_found(about_aura: bool, items: list[dict]) -> str:
    """The found quotes as the model sees them, each with its date."""
    if not items:
        return ""
    lines = []
    for it in items:
        mark = it.get("mark") or "older message"
        lines.append(f"- [{it['when']}] OLD · p{it['part']} #{it['seq']}, "
                     f"{'the exchange' if about_aura else 'the user said'}: …{it['snip']}… "
                     f"→ {mark}")
    head = ("[EARLIER IN THIS CHAT — " + ("exchanges" if about_aura else "the user's own words")
            + " from closed parts that share words with the user's message, found by code "
            "(quotes, not a summary; oldest first). They are older than every message in "
            "front of you, and may be outdated: anything said later wins over them. ")
    return (head + "recall seq=N opens the full spot. Use them only if they bear on the "
            "message]\n" + "\n".join(lines))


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
    newer = _newer_in_view(p)
    for _s, _ts, r, full, got in sorted(keep, key=lambda x: x[1]):   # Oldest first (code)
        snip = hide_forgotten(p, _snippet(full, got, AUTO_RECALL_WIDTH)
                              or " ".join(full.split())[:2 * AUTO_RECALL_WIDTH])
        ts = float(r.get("ts") or 0)
        try:
            from .cheatsheet import changed_since
            mark = changed_since(snip, ts)
        except Exception:                     # noqa: BLE001
            mark = ""
        if not mark:
            # the fact list may not know it yet: the chat in view may already
            # hold a newer message of the user's with the same words
            when, said = newer(got, ts)
            if when:
                mark = f'newer in the chat ({when}): "…{said}…"'
        items.append({"ts": ts, "when": time.strftime("%d %b %Y", time.localtime(ts)),
                      "part": r.get("part"), "seq": r.get("from"), "snip": snip,
                      "mark": mark})
    # every quote is marked OLD by code; a newer word on the same thing — in
    # the fact list or in the chat in view — is named next to it
    return about_aura, items


def _newer_in_view(chat_path: Path):
    """A check for an old quote: does the chat in view (the open part, not the
    question being answered) hold a NEWER message of the user's with the same
    words? Returns (its date, its words around the match), or ("", ""): the
    newer words go next to the old ones. Code only: words and saved times."""
    p = Path(chat_path)
    recs = [r for r in _read_jsonl(p)
            if r.get("role") == "user" and not r.get("record") and not r.get("carried")
            and r.get("by") in (None, "user") and _text(r).strip()]
    recs = recs[:-1]                          # The question being answered now
    seen = [(float(r.get("ts") or 0), _text(r), _word_set(_text(r))) for r in recs]

    def check(got: list[str], ts: float) -> tuple[str, str]:
        need = max(1, (len(got) + 1) // 2)
        for when, text, words in reversed(seen):    # Newest first
            hits = [w for w in got if _has_word(words, w)]
            if when > float(ts or 0) and len(hits) >= need:
                said = hide_forgotten(p, _snippet(text, hits, AUTO_RECALL_WIDTH // 2)
                                      or " ".join(text.split())[:AUTO_RECALL_WIDTH])
                return time.strftime("%d %b %Y", time.localtime(when)), said
        return "", ""
    return check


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


_ABOUT_AURA = re.compile(r"\byou\s+(?:\w+\s+)?(?:told|said|recommend\w*|suggest\w*|mention\w*|"
                         r"gave|listed|wrote|explain\w*|describ\w*|propos\w*|answer\w*)\b|"
                         r"\byour\s+(?:answer|advice|suggestion|recommendation|list)", re.I)


def _just_a_question(text: str) -> bool:
    """A message that only asks (short, with a '?'): repeating it tells nothing."""
    t = " ".join((text or "").split())
    return "?" in t and len(t) < 160


