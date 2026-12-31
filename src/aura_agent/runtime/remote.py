"""Authenticated process client for the running Desktop core.

This is a transport only: it never constructs an AgentLoop, model, mediator, or
credential backend. Profile/workspace identity comes from the real HTTP hello.
"""
from __future__ import annotations

from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import socket
import threading
from typing import Callable, Iterator
from urllib.parse import urlparse

from .. import __version__, paths
from ..uiserver.attach import AttachCredential, AttachError

_JSON_LIMIT = 64 * 1024 * 1024
_SSE_FRAME_LIMIT = 2 * 1024 * 1024
# The producer writes each JSON payload on one physical `data:` line.
# Allow the field/newline envelope without weakening the aggregate data limit.
_SSE_LINE_LIMIT = _SSE_FRAME_LIMIT + 64


class RemoteProtocolError(AttachError):
    """The remote endpoint failed the identity or wire protocol contract."""


class RemoteApiError(AttachError):
    """A well-formed Aura API reply reported an application error."""

    def __init__(self, status: int, message: str, payload=None):
        self.status, self.message, self.payload = status, message, payload
        super().__init__(f"Aura API error {status}: {message}")


@dataclass(frozen=True)
class RemoteEvent:
    cursor: int
    kind: str
    data: dict


def _body(response, limit: int) -> bytes:
    declared = response.getheader("Content-Length")
    if declared is not None:
        try:
            if int(declared) > limit:
                raise RemoteProtocolError("Aura response exceeds its size limit")
        except ValueError as error:
            raise RemoteProtocolError("invalid Aura Content-Length") from error
    data = response.read(limit + 1)
    if len(data) > limit:
        raise RemoteProtocolError("Aura response exceeds its size limit")
    return data


def _error_message(payload, status: int) -> str:
    if isinstance(payload, dict) and isinstance(payload.get("error"), str):
        return payload["error"] or f"HTTP {status}"
    return f"HTTP {status}"


class RemoteCore:
    """One authenticated endpoint, not another engine or configuration store."""

    def __init__(self, *, credential: AttachCredential, profile: str,
                 workspace: Path | None):
        if not isinstance(credential, AttachCredential):
            raise RemoteProtocolError("invalid Desktop attach credential")
        parsed = urlparse(credential.url)
        if credential.profile != profile:
            raise RemoteProtocolError("attach credential is for a different profile")
        if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "::1"}
                or parsed.username or parsed.password or parsed.params
                or parsed.query or parsed.fragment or parsed.path not in {"", "/"}):
            raise RemoteProtocolError("attach endpoint is not a guarded loopback HTTP core")
        try:
            self.port = parsed.port
        except ValueError as error:
            raise RemoteProtocolError("invalid Desktop loopback port") from error
        if self.port is None:
            raise RemoteProtocolError("Desktop loopback port is missing")
        self.credential = credential
        self.host = parsed.hostname
        self.profile = profile
        self.workspace = Path(workspace).resolve() if workspace is not None else None

    @classmethod
    def discover(cls, *, profile_name: str | None, eng: Path,
                 credential_loader: Callable[[str | None], AttachCredential | None]
                 | None = None) -> "RemoteCore":
        """Discover and validate the already-running core; never start another."""
        if credential_loader is None:
            from ..uiserver.attach import read_credential
            credential_loader = lambda name: read_credential(name, eng)  # noqa: E731
        credential = credential_loader(profile_name)
        if credential is None:
            raise AttachError(
                "could not authenticate to the running Desktop for this profile")
        profile = profile_name or paths.profile_name()
        core = cls(credential=credential, profile=profile,
                   workspace=paths.workspace_for(eng))
        hello = core.json("GET", "/api/v1/hello")
        if not isinstance(hello, dict) or hello.get("api") != 1:
            raise RemoteProtocolError("running core uses an unknown API version")
        if hello.get("version") != __version__:
            raise RemoteProtocolError("Desktop and CLI protocol versions differ")
        remote_profile = hello.get("work_profile",
                                   hello.get("profile"))
        if remote_profile != core.profile:
            raise RemoteProtocolError("running Desktop belongs to a different profile")
        folder = (hello.get("project") or {}).get("folder")
        if (not isinstance(folder, str) or core.workspace is None
                or Path(folder).resolve() != core.workspace):
            raise RemoteProtocolError("running Desktop belongs to a different project")
        return core

    def _connect(self, timeout: float | None = 30.0) -> HTTPConnection:
        return HTTPConnection(self.host, self.port, timeout=timeout)

    def json(self, method: str, path: str, body=None, *, timeout: float = 30.0):
        if not path.startswith("/api/v1/"):
            raise RemoteProtocolError("refusing a non-Aura API path")
        headers = self.credential.headers()
        headers["Accept"] = "application/json"
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8")
            headers["Content-Type"] = "application/json"
        connection = self._connect(timeout)
        try:
            connection.request(method.upper(), path, body=payload, headers=headers)
            response = connection.getresponse()
            data = _body(response, _JSON_LIMIT)
            if response.getheader("X-Aura-API") != "1":
                raise RemoteProtocolError("Aura API response protocol is missing or wrong")
            decoded = None
            if data:
                try:
                    decoded = json.loads(data.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    raise RemoteProtocolError("invalid Aura JSON response") from error
            if response.status == 204:
                return None
            if response.status == 304:
                raise RemoteProtocolError("unexpected cached Aura API reply")
            if response.status >= 300:
                raise RemoteApiError(response.status,
                                     _error_message(decoded, response.status), decoded)
            if decoded is None:
                raise RemoteProtocolError("empty Aura JSON response")
            return decoded
        except RemoteProtocolError:
            raise
        except (HTTPException, OSError) as error:
            raise RemoteProtocolError("could not communicate with the Desktop core") from error
        finally:
            connection.close()

    def events(self, *, after: int, stop_event: threading.Event | None = None
               ) -> Iterator[RemoteEvent]:
        """Replay/follow Aura frames; reconnect from the last applied cursor."""
        if type(after) is not int or after < 0:
            raise ValueError("event cursor must be a non-negative integer")
        stop = stop_event if stop_event is not None else threading.Event()
        return self._iter_events(after, stop)

    def _iter_events(self, cursor: int, stop: threading.Event) -> Iterator[RemoteEvent]:
        while not stop.is_set():
            connection = self._connect(30.0)
            response = None
            try:
                headers = self.credential.headers()
                headers["Accept"] = "text/event-stream"
                connection.request("GET", f"/api/v1/events?after={cursor}", headers=headers)
                response = connection.getresponse()
                if response.getheader("X-Aura-API") != "1":
                    raise RemoteProtocolError(
                        "Desktop event response protocol is missing or wrong")
                if response.status != 200:
                    payload = None
                    data = _body(response, _JSON_LIMIT)
                    try:
                        payload = json.loads(data.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        pass
                    raise RemoteApiError(response.status,
                                         _error_message(payload, response.status), payload)
                if not (response.getheader("Content-Type", "")
                        .lower().startswith("text/event-stream")):
                    raise RemoteProtocolError("Desktop reply is not an event stream")
                for event in self._read_frames(response, cursor, stop):
                    cursor = event.cursor
                    yield event
                return
            except (socket.timeout, HTTPException, OSError):
                # A partial frame is never applied. Replay the accepted cursor on
                # a new connection, preserving the server's ordered-event contract.
                if stop.is_set():
                    return
                if stop.wait(0.1):
                    return
            finally:
                if response is not None:
                    response.close()
                connection.close()

    def _read_frames(self, response, cursor: int,
                     stop: threading.Event) -> Iterator[RemoteEvent]:
        fields: dict[str, bytes] = {}
        parts: list[bytes] = []
        size = 0
        while not stop.is_set():
            line = response.readline(_SSE_LINE_LIMIT + 1)
            if not line:
                raise ConnectionError("Desktop event stream ended")
            if len(line) > _SSE_LINE_LIMIT:
                raise RemoteProtocolError("Desktop event line exceeds its size limit")
            if line in {b"\n", b"\r\n"}:
                size = 0
                if not parts:
                    fields = {}
                    continue
                data = b"".join(parts)
                parts = []
                if len(data) > _SSE_FRAME_LIMIT:
                    raise RemoteProtocolError("Desktop event exceeds its size limit")
                try:
                    event_id = int(fields.get(b"id", b"0"))
                    kind = fields.get(b"event", b"message").decode("utf-8")
                    body = json.loads(data.decode("utf-8"))
                except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
                    raise RemoteProtocolError("invalid Desktop event frame") from error
                fields = {}
                if not kind or not isinstance(body, dict) or event_id < 0:
                    raise RemoteProtocolError("invalid Desktop event identity")
                if event_id > cursor and kind != "reload":
                    cursor = event_id
                yield RemoteEvent(cursor=cursor, kind=kind, data=body)
                continue
            if line.startswith(b":"):
                continue
            name, separator, value = line.partition(b":")
            if not separator or name not in {b"id", b"event", b"data"}:
                raise RemoteProtocolError("unknown Desktop event field")
            if value.startswith(b" "):
                value = value[1:]
            value = value.rstrip(b"\r\n")
            if name == b"data":
                size += len(value) + 1
                if size > _SSE_FRAME_LIMIT:
                    raise RemoteProtocolError("Desktop event exceeds its size limit")
                parts.append(value)
                parts.append(b"\n")
            else:
                if len(value) > 256:
                    raise RemoteProtocolError("invalid Desktop event metadata")
                fields[name] = value
