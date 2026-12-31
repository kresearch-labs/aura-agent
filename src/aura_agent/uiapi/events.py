"""The SSE event stream with replay by last event id (plan E.6).

Client connects (GET, signed in); we first replay everything newer than
`after` from the bus's ring (a ring miss answers with a `reload` event),
then stream live with a 15 s comment heartbeat so proxies keep the socket.
"""

from __future__ import annotations

import json


def _write(h, ev_id, kind, ev):
    data = getattr(ev, "data", ev)
    if isinstance(data, dict):
        env = {"chat": getattr(ev, "chat", None)}
        env.update(data)                      # The event's own fields win
        body = json.dumps(env, default=str)
    else:
        body = json.dumps({"chat": getattr(ev, "chat", None), "data": data},
                          default=str)
    h.wfile.write(f"id: {ev_id}\nevent: {kind}\ndata: {body}\n\n".encode())
    h.wfile.flush()


def handle_events(h, bus, after: int) -> None:
    h.send_response(200)
    h.send_header("Content-Type", "text/event-stream; charset=utf-8")
    h.send_header("Cache-Control", "no-store")
    h.send_header("Connection", "keep-alive")
    h.end_headers()
    h.close_connection = False
    try:
        h.wfile.write(b": open\n\n")
        h.wfile.flush()
        # Subscribe before the replay snapshot. Any publish racing this point
        # lands in both the ring and this queue; the id check below dedupes it.
        q = bus.subscribe()
        missed = bus.since(after)
        if missed is None:
            _write(h, after, "reload", {})
            missed = []
        for ev in missed:
            _write(h, ev.id, ev.kind, ev)
            after = ev.id
        try:
            while True:
                if q.behind:
                    # A bounded subscriber dropped at least one live event.
                    _write(h, after, "reload", {})
                    return
                try:
                    ev = q.get(timeout=15)
                except Exception:                     # noqa: BLE001 - queue empty → heartbeat
                    h.wfile.write(b": ping\n\n")
                    h.wfile.flush()
                    continue
                if ev.id <= after:
                    continue
                _write(h, ev.id, ev.kind, ev)
                after = ev.id
        finally:
            bus.unsubscribe(q)
    except (BrokenPipeError, ConnectionResetError, OSError):
        h.close_connection = True
