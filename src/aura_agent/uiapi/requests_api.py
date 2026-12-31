"""Open request list and hash-checked answers (plan 3.4).

The answer the user sent is returned to the engine thread; only the PUBLIC
payload ever leaves this process.
"""

from __future__ import annotations

import json

from .errors import Refused


def _json(h, code: int, payload: dict) -> None:
    h.answer(code, json.dumps(payload, default=str).encode(),
             "application/json; charset=utf-8")


def requests_list(h, app, query) -> None:
    req = app.runtimes.requests
    open_ = [
        {"id": r.id, "chat": r.chat, "kind": r.kind, "hash": r.hash,
         "payload": {k: v for k, v in r.payload.items() if k != "secret"}}
        for r in req.open()
    ]
    _json(h, 200, {"open": open_})


def request_answer(h, app, rid: str, body) -> None:
    value = body["answer"]
    if isinstance(value, dict) and body.get("reason"):
        value["reason"] = str(body["reason"])
    elif body.get("reason") and not isinstance(value, (dict, list)):
        value = {"choice": value, "reason": str(body["reason"])}
    result = app.runtimes.requests.answer(rid, str(body["hash"]), value)
    if result == "closed":
        status = 409 if app.runtimes.requests.is_closed(rid) else 404
        _json(h, status, {
            "error": "That request was already answered." if status == 409
                     else "That request does not exist.",
            "code": "closed" if status == 409 else "not_found"})
        return
    if result == "changed":
        from ..uiserver import http as _H
        body_bytes = json.dumps(
            {"error": "That request changed since you opened the card — "
                      "close it and look again.", "code": "changed"}).encode()
        h.answer(409, body_bytes, "application/json; charset=utf-8")
        return
    _json(h, 200, {"ok": True})
