"""Numbered in-memory event bus with a bounded ring and non-blocking subscribers."""

from __future__ import annotations

import itertools
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field

RING = 5000


@dataclass
class Event:
    id: int
    kind: str
    chat: str | None
    data: object
    ts: float = field(default_factory=time.time)


class Sub:
    """One subscriber's bounded queue. A full queue never blocks the publisher:
    the oldest events drop away and the subscriber is marked behind, which the
    SSE layer answers with a reload (events.py)."""

    def __init__(self, size: int = RING):
        self.q: queue.Queue[Event] = queue.Queue(maxsize=size)
        self.behind = False

    def offer(self, ev: Event) -> None:
        try:
            self.q.put_nowait(ev)
        except queue.Full:
            self.behind = True
            try:
                self.q.get_nowait()
            except queue.Empty:
                pass
            try:
                self.q.put_nowait(ev)
            except queue.Full:
                pass

    def get(self, timeout: float | None = None) -> Event:
        return self.q.get(timeout=timeout)


class Bus:
    def __init__(self, ring: int = RING):
        self._ids = itertools.count(1)
        self._ring: deque[Event] = deque(maxlen=ring)
        self._subs: list[Sub] = []
        self._lock = threading.Lock()

    def publish(self, chat: str | None, kind: str, data: object) -> Event:
        with self._lock:
            # Allocation and insertion are one operation: a cursor can never
            # advance past an earlier event whose ID has not been published yet.
            ev = Event(next(self._ids), kind, chat, data)
            self._ring.append(ev)
            subs = list(self._subs)
            # Delivery is nonblocking but ordered. A publisher cannot enqueue a
            # newer event while an earlier one is mid-delivery to a subscriber.
            for s in subs:
                s.offer(ev)
        return ev

    def cursor(self) -> int:
        """The highest event ID already published to the ring, or zero."""
        with self._lock:
            return self._ring[-1].id if self._ring else 0

    def since(self, after: int) -> list[Event] | None:
        """Events newer than `after`; None when they fell out of the ring."""
        with self._lock:
            if self._ring and after < self._ring[0].id - 1:
                return None
            return [e for e in self._ring if e.id > after]

    def subscribe(self) -> Sub:
        s = Sub()
        with self._lock:
            self._subs.append(s)
        return s

    def unsubscribe(self, s: Sub) -> None:
        with self._lock:
            if s in self._subs:
                self._subs.remove(s)

    def recent(self, n: int = 10) -> list[Event]:
        """The newest n events, oldest first (the developer page's bus read)."""
        with self._lock:
            return list(self._ring)[-n:]
