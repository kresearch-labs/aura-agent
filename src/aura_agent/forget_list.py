"""forget_list.py — what the person asked Aura to forget, kept per chat.

When the person says "forget …" (in a chat — the answer's [forget: …] line — or
with memory forget), the topic is kept here (never the value) with the person's
own words for it. Those words are hidden — [forgotten] — in everything the
model sees from then on, IN THAT CHAT; the chat files keep them. The topics are
listed on every call of that chat so the model never uses, repeats or hints at
them.

Per chat: a forget belongs to the chat it was said in — copies of the chat and
chats forked from it included (matched by the chat's id, written in its own
file) — and never reaches other chats. Forgets saved before this have no chat
id and still apply everywhere, so nothing already forgotten comes back.

The forget entries it held are still read from its old file, so nothing
forgotten comes back.
"""
from __future__ import annotations

import json
import time
from pathlib import Path


def path() -> Path:
    from .paths import aura_home
    return aura_home() / "memory" / "forgotten.jsonl"


def _legacy() -> Path:
    from .paths import aura_home
    return aura_home() / "memory" / "cheatsheet.jsonl"


def _read_file(p: Path) -> list[dict]:
    out = []
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for ln in f:
                ln = ln.strip()
                if ln:
                    try:
                        out.append(json.loads(ln))
                    except json.JSONDecodeError:
                        continue
    except OSError:
        pass
    return out


def chat_keys(chat_path) -> set[str]:
    """The chat's own id and the id of the chat it was forked from, read from
    the chat file's meta record (near its start — only the first lines are
    read); the file name when the chat has no meta record."""
    keys: set[str] = set()
    if not chat_path:
        return keys
    p = Path(chat_path)
    files = [p]
    try:
        from .chat_parts import part_files
        files += part_files(p)
    except Exception:                          # noqa: BLE001
        pass
    for f in files:
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for n, ln in enumerate(fh):
                    if n > 50:
                        break
                    if '"meta"' not in ln:
                        continue
                    try:
                        r = json.loads(ln)
                    except json.JSONDecodeError:
                        continue
                    if r.get("record") == "meta":
                        if r.get("id"):
                            keys.add(str(r["id"]))
                        if r.get("parent"):
                            keys.add(str(r["parent"]))
                        break
        except OSError:
            continue
        if keys:
            break
    if not keys and p.name:
        keys.add("file:" + p.stem)
    return keys


def entries(chat_path=None) -> list[dict]:
    """The forget entries, oldest first (this file + the old fact list's).
    chat_path: only those that apply to that chat — its own (by chat id) and
    the old ones saved before forgets were kept per chat. None: all."""
    evs = [e for e in _read_file(_legacy()) if e.get("op") == "forget"] + _read_file(path())
    if chat_path is not None:
        keys = chat_keys(chat_path)
        evs = [e for e in evs if not e.get("chat_id") or str(e.get("chat_id")) in keys]
    return sorted(evs, key=lambda e: (float(e.get("ts") or 0), float(e.get("at") or 0)))


def forget(what: str, *, ts: float, chat: str = "", seq: int = 0,
           hide_also: list[str] | None = None, topic: str = "", chat_id: str = "") -> int:
    """Keep one forget entry for one chat (chat_id: the chat's own id).
    hide_also: the person's own words for the thing, hidden from now on (the
    topic itself when none are given and it is short enough to be the thing,
    e.g. "/memory forget Marta"). Returns 1 when kept."""
    words = " ".join(str(what or "").split())
    hide = [" ".join(str(h).split()) for h in (hide_also or []) if str(h).strip()]
    if not hide and words and len(words.split()) <= 6:
        hide = [words]
    if not hide and not words:
        return 0
    t = " ".join(str(topic or "").split())[:80]
    # a topic that holds a hidden word would repeat the forgotten thing
    if t and any(h.lower() in t.lower() for h in hide):
        t = ""
    rec = {"op": "forget", "subject": words.lower()[:80], "ts": round(float(ts or 0), 3),
           "chat": chat, "seq": int(seq or 0), "at": round(time.time(), 3),
           "hide": list(dict.fromkeys(hide))[:40]}
    if chat_id:
        rec["chat_id"] = str(chat_id)
    if t:
        rec["topic"] = t
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return 1


def _date(ts) -> str:
    try:
        return time.strftime("%d %b %Y", time.localtime(float(ts)))
    except (TypeError, ValueError, OverflowError, OSError):
        return "?"


def forgotten_block(chat_path=None) -> str:
    """The topics the person asked Aura to forget in this chat (topics only,
    never the values), for every call: the model must not use, repeat or hint
    at them. "" when there are none. It changes only when something new is
    forgotten."""
    seen, lines = set(), []
    for ev in entries(chat_path):
        t = ev.get("topic")
        if not t or t.lower() in seen:
            continue
        seen.add(t.lower())
        lines.append(f"- {t} (asked {_date(ev.get('ts'))})")
    if not lines:
        return ""
    return ("[FORGOTTEN — things the person asked Aura not to keep. Never use, repeat or hint "
            "at what they were, and don't recover them from other messages; if asked, say "
            "only that it was removed at their request.]\n" + "\n".join(lines[-40:]))


def hidden_words(chat_path=None) -> list[str]:
    """Words of what the person asked to forget in this chat (hidden in what
    the model sees)."""
    out: list[str] = []
    for ev in entries(chat_path):
        out += [w for w in ev.get("hide") or [] if len(w) > 2]
    return list(dict.fromkeys(out))
