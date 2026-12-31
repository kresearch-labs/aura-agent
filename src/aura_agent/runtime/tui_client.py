"""The local terminal face of a running Desktop TUIViewHost."""
from __future__ import annotations

import http.client
import os
import queue
import socket
import sys
import threading

from .. import ui
from ..tui.term import Terminal
from . import tui_frames as frames
from .remote import RemoteApiError, RemoteCore, RemoteProtocolError

_TRANSPORT_ERRORS = (OSError, http.client.HTTPException, frames.TuiProtocolError,
                     RemoteProtocolError, EOFError)


class _NoLocalOutput:
    """Let Terminal configure the real input TTY without duplicating output."""
    encoding = "utf-8"

    def write(self, text):
        return len(text)

    def flush(self):
        pass

    def fileno(self):
        stream = sys.__stdout__
        if stream is None:
            raise RuntimeError("no local terminal stdout")
        return stream.fileno()

    def reconfigure(self, **_kwargs):
        pass


class _InputThread(threading.Thread):
    """Relay unexpected input-thread defects to the cleanup-owning thread."""

    def __init__(self, owner: "AttachedTerminal"):
        super().__init__(daemon=True, name="aura-cli-terminal-input")
        self.owner = owner
        self.error: BaseException | None = None

    def run(self) -> None:
        try:
            self.owner._send_keys()
        except BaseException as error:
            self.error = error
            self.owner._abort_input()


class AttachedTerminal:
    """A thin terminal transport, never a local AgentLoop constructor."""

    def __init__(self, core: RemoteCore, *, terminal=None):
        self.core = core
        self.terminal = terminal if terminal is not None else Terminal(_NoLocalOutput())
        self.stop_event = threading.Event()
        self._writer_lock = threading.Lock()
        self._input_closed = False
        self._input_error = None
        self.conn = None
        self._sender = None

    def run(self, chat: str | None = None, *, task: str | None = None,
            name: str | None = None, fork: str | None = None,
            model_profile: str | None = None,
            session_file: str | None = None) -> int:
        started = False
        code = 1
        selected_ref = session_file if session_file is not None else chat
        self.conn = self.core._connect(30.0)
        try:
            columns, rows = self.terminal.size()
            request_headers = self.core.credential.headers()
            request_headers.update({
                "Content-Type": "application/x-ndjson",
                "Accept": "application/x-ndjson",
                "Transfer-Encoding": "chunked",
                "Connection": "close",
            })
            self.conn.putrequest("POST", "/api/v1/tty")
            for header_name, value in request_headers.items():
                self.conn.putheader(header_name, value)
            self.conn.endheaders()
            self._send_chunk(frames.encode_open(
                selected_ref, columns, rows, task=task, name=name, fork=fork,
                model_profile=model_profile))
            response = self.conn.getresponse()
            if response.getheader("X-Aura-API") != "1":
                raise RemoteProtocolError("terminal response has the wrong Aura protocol")
            if response.status != 200:
                raise RemoteApiError(response.status, "terminal connection refused")
            if not (response.getheader("Content-Type", "")
                    .lower().startswith("application/x-ndjson")):
                raise RemoteProtocolError("terminal reply is not a frame stream")
            self.terminal.start()
            started = True
            self._sender = _InputThread(self)
            self._sender.start()
            # HTTPResponse.read() de-chunks transparently. This protocol has
            # its own bounded frame parser, so consume the untouched byte stream.
            raw_body = response.fp
            if raw_body is None:
                raise RemoteProtocolError("terminal body stream is unavailable")
            for raw in frames.read_chunks(raw_body):
                frame = frames.decode_frame(raw)
                kind = frame["kind"]
                if kind == "ping":
                    continue
                if kind == "output":
                    text = frames.decode_output(frame)
                    self._write_output(text)
                elif kind == "error":
                    ui.warn(frames.decode_error(frame))
                elif kind == "done":
                    code = frames.decode_done(frame)
                    break
                else:
                    raise frames.TuiProtocolError("unknown terminal output frame")
            else:
                raise RemoteProtocolError("terminal stream ended without a completion")
        except (OSError, http.client.HTTPException, frames.TuiProtocolError,
                RemoteProtocolError, RemoteApiError, EOFError) as error:
            cause = self._input_error if self._input_error is not None else error
            if getattr(self._sender, "error", None) is None:
                ui.warn(f"terminal connection failed: {cause}")
        finally:
            self.stop_event.set()
            if started:
                try:
                    self.terminal.stop()
                except Exception:
                    pass
            try:
                # If the view ended without sending the body terminator, waking
                # the server is preferable to holding its connection slot open.
                self._end_input()
            except (OSError, RuntimeError, ValueError):
                pass
            if self.conn is not None:
                try:
                    self.conn.close()
                except OSError:
                    pass
            if self._sender is not None and self._sender is not threading.current_thread():
                self._sender.join(timeout=5)
        input_bug = getattr(self._sender, "error", None)
        if input_bug is not None:
            raise input_bug
        return code

    def _send_chunk(self, payload: bytes) -> None:
        with self._writer_lock:
            if self._input_closed:
                raise RemoteProtocolError("terminal input is already closed")
            if self.conn is None:
                raise RemoteProtocolError("terminal connection is unavailable")
            self.conn.send(frames.chunk_bytes(payload))

    def _end_input(self) -> None:
        with self._writer_lock:
            if self._input_closed or self.conn is None or self.conn.sock is None:
                return
            self._input_closed = True
            self.conn.send(frames.LAST_CHUNK)

    def _send_keys(self) -> None:
        try:
            while not self.stop_event.is_set():
                try:
                    key = self.terminal.keys.get(timeout=0.25)
                except queue.Empty:
                    self._send_chunk(frames.encode_ping())
                    continue
                if key.id == "resize":
                    self._send_chunk(frames.encode_resize(*self.terminal.size()))
                elif key.id == "ctrl+z" and os.name != "nt":
                    self._suspend_local()
                    continue
                else:
                    self._send_chunk(frames.encode_key(key))
        except _TRANSPORT_ERRORS as error:
            self._input_error = error
            self._abort_input()

    def _abort_input(self) -> None:
        self.stop_event.set()
        try:
            if self.conn is not None and self.conn.sock is not None:
                self.conn.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def _suspend_local(self) -> None:
        """Suspend this attached face, never the shared hosted application."""
        import signal
        self.terminal.stop()
        try:
            os.kill(os.getpid(), signal.SIGTSTP)
        finally:
            self.terminal.start()

    @staticmethod
    def _write_output(text: str) -> None:
        try:
            sys.stdout.write(text)
        except UnicodeEncodeError:
            encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
            sys.stdout.write(text.encode(encoding, "replace").decode(encoding, "replace"))
        sys.stdout.flush()
