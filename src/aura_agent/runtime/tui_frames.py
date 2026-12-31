"""Bounded version-1 wire frames for the shared, local Aura terminal view."""
from __future__ import annotations

import json
import math
import re

from ..tui.keys import Key

MAX_FRAME = 8 * 1024 * 1024
MAX_KEY_TEXT = 1024 * 1024
_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_+.\-]{0,63}$")


class TuiProtocolError(ValueError):
    pass


def encode_key(key: Key) -> bytes:
    return _encode("key", {"id": key.id, "text": key.text, "meta": key.meta})


def encode_output(text: str) -> bytes:
    return _encode("output", {"text": text})


def encode_open(chat: str | None, columns: int, rows: int, *,
                task: str | None = None, name: str | None = None,
                fork: str | None = None, model_profile: str | None = None) -> bytes:
    return _encode("open", {"chat": chat, "columns": columns, "rows": rows,
                            "task": task, "name": name, "fork": fork,
                            "model_profile": model_profile})


def encode_close() -> bytes:
    return _encode("close", {})


def encode_done(code: int) -> bytes:
    return _encode("done", {"code": code})


def encode_error(text: str) -> bytes:
    return _encode("error", {"text": text[:2000]})


def encode_ping() -> bytes:
    return _encode("ping", {})


def encode_resize(columns: int, rows: int) -> bytes:
    return _encode("resize", {"columns": columns, "rows": rows})


def _encode(kind: str, data: dict) -> bytes:
    try:
        payload = json.dumps({"v": 1, "kind": kind, "data": data},
                             ensure_ascii=False, allow_nan=False,
                             separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise TuiProtocolError("unserializable terminal frame") from error
    if len(payload) > MAX_FRAME:
        raise TuiProtocolError("terminal frame is too large")
    return payload


def decode_frame(payload: bytes) -> dict:
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise TuiProtocolError("terminal frame is not bytes")
    payload = bytes(payload)
    if not payload or len(payload) > MAX_FRAME:
        raise TuiProtocolError("terminal frame has an invalid size")
    try:
        frame = json.loads(payload.decode("utf-8"), parse_constant=_invalid_constant)
    except (ValueError, TypeError, UnicodeDecodeError, RecursionError) as error:
        raise TuiProtocolError("invalid terminal JSON frame") from error
    if (not isinstance(frame, dict) or type(frame.get("v")) is not int
            or frame["v"] != 1 or not isinstance(frame.get("kind"), str)
            or not isinstance(frame.get("data"), dict)):
        raise TuiProtocolError("invalid terminal frame envelope")
    return frame


def decode_key(frame: dict) -> Key:
    if frame.get("kind") != "key":
        raise TuiProtocolError("expected a keyboard frame")
    data = frame["data"]
    identity, text, meta = data.get("id"), data.get("text"), data.get("meta", {})
    if (not isinstance(identity, str) or _ID.fullmatch(identity) is None
            or not isinstance(text, str) or len(text) > MAX_KEY_TEXT
            or not isinstance(meta, dict)):
        raise TuiProtocolError("invalid keyboard event")
    # Coordinates/modifiers are finite, bounded JSON only. Preserve them exactly.
    _metadata(meta, depth=0)
    return Key(identity, text, meta)


def decode_output(frame: dict) -> str:
    if frame.get("kind") != "output" or not isinstance(frame["data"].get("text"), str):
        raise TuiProtocolError("invalid terminal output")
    return frame["data"]["text"]


def decode_open(frame: dict) -> tuple[str | None, int, int]:
    if frame.get("kind") != "open":
        raise TuiProtocolError("first terminal frame must be open")
    data = frame["data"]
    chat = data.get("chat")
    if chat is not None and (not isinstance(chat, str) or len(chat) > 4096):
        raise TuiProtocolError("invalid chat reference")
    columns, rows = _size(data)
    _validate_session_options(data)
    return chat, columns, rows


def _validate_session_options(data: dict) -> None:
    remaining = set(data) - {"chat", "columns", "rows"}
    if remaining - {"task", "name", "fork", "model_profile"}:
        raise TuiProtocolError("unknown CLI session option")
    for key in remaining:
        value = data[key]
        if value is not None and (
                not isinstance(value, str)
                or len(key) > 16
                or len(value) > (MAX_KEY_TEXT if key == "task" else 4096)):
            raise TuiProtocolError("invalid CLI session option")


def decode_resize(frame: dict) -> tuple[int, int]:
    if frame.get("kind") != "resize":
        raise TuiProtocolError("expected a resize frame")
    return _size(frame["data"])


def decode_done(frame: dict) -> int:
    if frame.get("kind") != "done":
        raise TuiProtocolError("expected a terminal completion")
    code = frame["data"].get("code")
    if type(code) is not int or not -255 <= code <= 255:
        raise TuiProtocolError("invalid terminal exit code")
    return code


def decode_error(frame: dict) -> str:
    if frame.get("kind") != "error" or not isinstance(frame["data"].get("text"), str):
        raise TuiProtocolError("invalid terminal error frame")
    return frame["data"]["text"][:2000]


def _size(data: dict) -> tuple[int, int]:
    columns, rows = data.get("columns"), data.get("rows")
    if (type(columns) is not int or type(rows) is not int
            or not 20 <= columns <= 2000 or not 6 <= rows <= 500):
        raise TuiProtocolError("invalid terminal dimensions")
    return columns, rows


def _invalid_constant(value):
    raise ValueError("non-finite JSON number")


def _metadata(value, depth: int) -> None:
    if depth > 12:
        raise TuiProtocolError("key metadata is nested too deeply")
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise TuiProtocolError("non-finite key metadata")
        return
    if isinstance(value, dict):
        if len(value) > 256:
            raise TuiProtocolError("too much key metadata")
        for key, child in value.items():
            if not isinstance(key, str) or len(key) > 256:
                raise TuiProtocolError("invalid key metadata name")
            _metadata(child, depth + 1)
        return
    if isinstance(value, list):
        if len(value) > 4096:
            raise TuiProtocolError("too much key metadata")
        for child in value:
            _metadata(child, depth + 1)
        return
    raise TuiProtocolError("unsupported key metadata")


def read_chunks(stream):
    """Read bounded HTTP/1.1 chunked bodies, preserving each payload."""
    while True:
        line = stream.readline(132)
        if not line:
            raise EOFError("terminal stream closed")
        if len(line) > 131 or not line.endswith(b"\r\n"):
            raise TuiProtocolError("invalid chunk delimiter")
        try:
            token = line[:-2].split(b";", 1)[0]
            if not token or any(c not in b"0123456789abcdefABCDEF" for c in token):
                raise ValueError("invalid chunk length")
            length = int(token, 16)
        except ValueError as error:
            raise TuiProtocolError("invalid chunk length") from error
        if length == 0:
            trailer = stream.readline(132)
            if trailer not in {b"\r\n", b"\n"}:
                raise TuiProtocolError("invalid terminal trailer")
            return
        if length > MAX_FRAME:
            raise TuiProtocolError("terminal chunk is too large")
        data = _read_exact(stream, length + 2)
        if len(data) != length + 2 or data[-2:] != b"\r\n":
            raise TuiProtocolError("incomplete terminal chunk")
        yield data[:-2]


def _read_exact(stream, amount: int) -> bytes:
    data = bytearray()
    while len(data) < amount:
        part = stream.read(amount - len(data))
        if not part:
            break
        data.extend(part)
    return bytes(data)


def chunk_bytes(payload: bytes) -> bytes:
    if len(payload) > MAX_FRAME:
        raise TuiProtocolError("terminal chunk is too large")
    return f"{len(payload):X}\r\n".encode("ascii") + payload + b"\r\n"


LAST_CHUNK = b"0\r\n\r\n"
