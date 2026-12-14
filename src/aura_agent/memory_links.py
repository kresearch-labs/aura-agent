"""memory_links.py — "this changes that": links between exchanges.

When an exchange is indexed, code finds earlier exchanges that share its names
and key words (this chat and the person's other chats in the same folder), and
the index call — which is reading the new exchange anyway — says which of them
it changes, or none (memory_index.py). The link is kept both ways, in the chat
files of both ends (a copy of a chat carries its links with it):

    <chat>.parts/links.jsonl {"new": {chat, seq, ts}, "old": {chat, seq, ts}, "what": "..."}
                               (chat "" = this chat itself, so a copy keeps its links)

Nothing is deleted or rewritten: both exchanges stay word for word; the link
only points. At question time, an earlier exchange that is picked brings the
later ones that change it along (chains followed to the newest), shown in date
order, marked earlier / later (chat_parts.found_items).

Evidence: CUPMem (link when the new message is saved), StaleBench (names on
both the saving and the asking side).
"""
from __future__ import annotations

from pathlib import Path


def _file(chat_path: Path) -> Path:
    from .chat_parts import parts_dir
    return parts_dir(Path(chat_path)) / "links.jsonl"


def _end(chat: str, seq: int, ts: float) -> dict:
    return {"chat": str(chat), "seq": int(seq), "ts": round(float(ts or 0), 3)}


def add(new_chat_path: Path, new_seq: int, new_ts: float, old_chat_path: Path,
        old_seq: int, old_ts: float, what: str = "") -> dict | None:
    """Keep one link (new changes old) in both chats' files. Never links an
    exchange to itself or to a later one. In a chat's own file its own
    exchanges are written with no chat name ("") — a copy of the chat (a fork,
    a renamed file) keeps its links."""
    np, op = Path(new_chat_path), Path(old_chat_path)
    if (np.stem, int(new_seq)) == (op.stem, int(old_seq)) or float(old_ts or 0) > float(new_ts or 0):
        return None
    what = " ".join(str(what or "").split())[:160]
    from .chat_parts import _append
    first = None
    for owner in ([np, op] if np != op else [np]):
        rec = {"new": _end("" if np == owner else np.stem, new_seq, new_ts),
               "old": _end("" if op == owner else op.stem, old_seq, old_ts), "what": what}
        if not any(r.get("new") == rec["new"] and r.get("old") == rec["old"] for r in read(owner)):
            _append(_file(owner), rec)
        first = first or rec
    return first


def read(chat_path: Path) -> list[dict]:
    from .chat_parts import _read_jsonl
    return _read_jsonl(_file(chat_path))


def _who(end: dict, me: str) -> str:
    """The chat an end belongs to ("" = the file's own chat)."""
    return str(end.get("chat") or "") or me


def later_of(chat_path: Path, seq: int, chat: str | None = None, depth: int = 0) -> list[dict]:
    """Every later exchange that changes this one, following chains to the
    newest (A changed by B, B changed by C → B, C), oldest first. Each item:
    {chat, seq, ts, what, changes: <the seq it changes>} — chat is the real
    chat name (this chat's own name for its own exchanges)."""
    me = Path(chat_path).stem
    want = chat or me
    if depth > 20:
        return []
    out: list[dict] = []
    seen: set = set()
    for r in read(chat_path):
        o, n = r.get("old") or {}, r.get("new") or {}
        if _who(o, me) == want and int(o.get("seq") or 0) == int(seq):
            key = (_who(n, me), int(n.get("seq") or 0))
            if key in seen:
                continue
            seen.add(key)
            out.append({**n, "chat": key[0], "what": r.get("what", ""), "changes": int(seq),
                        "changes_chat": want})
            if key[0] == me:
                out += [x for x in later_of(chat_path, key[1], me, depth + 1)
                        if (x.get("chat"), x.get("seq")) not in seen]
    uniq: dict = {}
    for x in out:
        uniq.setdefault((x.get("chat"), int(x.get("seq") or 0)), x)
    return sorted(uniq.values(), key=lambda x: float(x.get("ts") or 0))


def earlier_of(chat_path: Path, seq: int) -> list[dict]:
    """The earlier exchanges this one changes (as the index call said)."""
    me = Path(chat_path).stem
    return [{**(r.get("old") or {}), "chat": _who(r.get("old") or {}, me), "what": r.get("what", "")}
            for r in read(chat_path)
            if _who(r.get("new") or {}, me) == me
            and int((r.get("new") or {}).get("seq") or 0) == int(seq)]


def changed_seqs(chat_path: Path) -> set[int]:
    """This chat's exchanges that change something earlier."""
    me = Path(chat_path).stem
    return {int((r.get("new") or {}).get("seq") or 0) for r in read(chat_path)
            if _who(r.get("new") or {}, me) == me}
