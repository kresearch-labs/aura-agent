"""Open approvals, questions and secrets that park the calling engine thread until answered once."""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from dataclasses import dataclass, field

DEFAULT_ANSWER = {"approval": "deny", "question": "", "secret": ""}


def digest(payload: dict) -> str:
    """Canonical-JSON SHA-256 of exactly what will run — the answer must name it."""
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode()
    ).hexdigest()[:32]


@dataclass
class Request:
    id: str
    kind: str                 # Approval | question | secret
    chat: str
    payload: dict
    hash: str
    created: float = field(default_factory=time.time)
    answer: object = None
    done: threading.Event = field(default_factory=threading.Event)


class Requests:
    def __init__(self, bus):
        self.bus = bus
        self.open_: dict[str, Request] = {}
        self._closed_chats: set[str] = set()
        self._closed_ids: set[str] = set()
        self._lock = threading.Lock()
        self.on_wait = lambda chat, waiting: None    # The chat list shows who waits

    def ask(self, chat: str, kind: str, payload: dict, default=None):
        if default is None:
            default = DEFAULT_ANSWER.get(kind, "")
        r = Request("r" + secrets.token_hex(6), kind, chat, payload,
                    digest(payload), answer=default)
        # the secret itself is never published — neither the value (there is none
        # yet) nor anything outside the public payload shape. The hash rides BOTH
        # top-level and inside the payload: the cards read payload.hash, and the
        # list route serves the stored payload — so the stored copy gets it too.
        public = {k: v for k, v in payload.items() if k != "secret"}
        public["hash"] = r.hash
        r.payload = public
        with self._lock:
            if chat in self._closed_chats:
                return default
            self.open_[r.id] = r
            # Bus publication is nonblocking. Keeping it in this critical section
            # makes ask/close linearizable: close either resolves this request or
            # prevents its open event entirely, never something in between.
            self.bus.publish(chat, "request_open",
                             {"id": r.id, "kind": kind, "hash": r.hash, "payload": public})
        self.on_wait(chat, True)
        r.done.wait()                                   # The engine thread waits here
        self.on_wait(chat, bool(self.open(chat)))
        self.bus.publish(chat, "request_closed", {"id": r.id})
        return r.answer

    def answer(self, rid: str, h: str, value) -> str | None:
        """None = accepted; 'closed' = unknown or already answered; 'changed' = hash mismatch."""
        with self._lock:
            r = self.open_.get(rid)
            if r is None:
                return "closed"
            if r.hash != h:
                return "changed"
            del self.open_[rid]
            self._closed_ids.add(rid)
        r.answer = value
        r.done.set()
        return None

    def close_chat(self, chat: str) -> int:
        """Close one chat's request scope and default its waiting requests.

        A stopped engine may still reach another ask after this snapshot. Keep
        the scope closed until a new turn or selected authorization activation
        explicitly reopens it.
        """
        with self._lock:
            self._closed_chats.add(chat)
            waiting = [r for r in self.open_.values() if r.chat == chat]
            for r in waiting:
                del self.open_[r.id]
                self._closed_ids.add(r.id)
        for r in waiting:
            r.answer = DEFAULT_ANSWER.get(r.kind, "")
            r.done.set()
        return len(waiting)

    def is_closed(self, rid: str) -> bool:
        """Whether this ID belonged to a request resolved by answer or stop."""
        with self._lock:
            return rid in self._closed_ids

    def reopen_chat(self, chat: str) -> None:
        """Allow prompts for a new turn or selected deferred authorization."""
        with self._lock:
            self._closed_chats.discard(chat)

    def open(self, chat: str | None = None) -> list[Request]:
        with self._lock:
            return [r for r in self.open_.values() if chat is None or r.chat == chat]
