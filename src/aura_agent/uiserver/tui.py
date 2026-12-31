"""One authenticated bidirectional view of the existing shared TUI."""
from __future__ import annotations

import threading

from ..runtime import tui_frames as frames
from ..runtime.tui_view import TUIViewHost
from ..tui.keys import Key


class _OutputStream:
    """The TUIViewHost/ChatApp stream boundary, backed by terminal frames."""
    encoding = "utf-8"

    def __init__(self, output):
        self.output = output

    def write(self, text):
        self.output(text)
        return len(text)

    def flush(self):
        return None


def handle_tui(h, app) -> None:
    if h.command != "POST":
        h._json_error(405, "method not allowed")
        return
    encoding = (h.headers.get("Transfer-Encoding") or "").lower()
    content_type = (h.headers.get("Content-Type") or "").lower()
    if (encoding != "chunked" or
            not content_type.startswith("application/x-ndjson")):
        h._json_error(415, "terminal view requires chunked ndjson", close=True)
        return
    h.close_connection = True
    h.clear_timeout()
    h.connection.settimeout(1.0)
    h.send_response(200)
    h.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
    h.send_header("Cache-Control", "no-store")
    h.send_header("Connection", "keep-alive")
    h.send_header("Transfer-Encoding", "chunked")
    h.end_headers()
    h.wfile.flush()

    writer_lock = threading.Lock()
    size_lock = threading.Lock()
    dimensions = [100, 30]
    host = None
    code = 0

    def size():
        with size_lock:
            return tuple(dimensions)

    def send(encoded: bytes) -> None:
        data = frames.chunk_bytes(encoded)
        with writer_lock:
            h.wfile.write(data)
            h.wfile.flush()

    def output(text: str) -> None:
        send(frames.encode_output(text))

    try:
        stream = frames.read_chunks(h.rfile)
        opening = frames.decode_frame(next(stream))
        chat, columns, rows = frames.decode_open(opening)
        with size_lock:
            dimensions[:] = [columns, rows]
        from ..runtime.cli_session import open_cli_session
        options = opening["data"]
        current = open_cli_session(
            app.runtimes, session_file=chat, name=options.get("name"),
            fork=options.get("fork"), task=options.get("task"),
            model_profile=options.get("model_profile"))
        selected_profile = options.get("model_profile")
        startup = (f"/profile {selected_profile}",) if selected_profile else ()
        host = TUIViewHost(app.runtimes, chat=current, output=_OutputStream(output),
                           size=size, task=options.get("task"),
                           startup_commands=startup)
        host.start()
        for packet in stream:
            frame = frames.decode_frame(packet)
            kind = frame["kind"]
            if kind == "ping":
                if not _host_alive(host):
                    break
                continue
            if kind == "key":
                host.feed(frames.decode_key(frame))
            elif kind == "resize":
                columns, rows = frames.decode_resize(frame)
                with size_lock:
                    dimensions[:] = [columns, rows]
                host.feed(Key("resize"))
            elif kind == "close":
                host.close(timeout=10)
                break
            else:
                raise frames.TuiProtocolError("unknown terminal input frame")
            if not _host_alive(host):
                break
    except (BrokenPipeError, ConnectionResetError):
        code = 1
    except (EOFError, OSError) as error:
        code = 1
        _error(send, f"terminal connection failed ({type(error).__name__})")
    except (frames.TuiProtocolError, ValueError, LookupError) as error:
        code = 1
        _error(send, str(error))
    except Exception as error:  # A view failure must not be a raw credential-bearing dump.
        code = 1
        _error(send, f"terminal view failed ({type(error).__name__})")
    finally:
        if host is not None:
            try:
                host.close(timeout=10)
            except Exception:
                code = 1
        try:
            send(frames.encode_done(code))
        except (OSError, ValueError):
            pass
        try:
            with writer_lock:
                h.wfile.write(frames.LAST_CHUNK)
                h.wfile.flush()
        except OSError:
            pass
        h.close_connection = True


def _host_alive(host) -> bool:
    # TUIViewHost.join propagates a host error instead of hiding it.
    host.join(timeout=0)
    thread = getattr(host, "_thread", None)
    if thread is not None:
        return thread.is_alive()
    done = getattr(host, "done", None)
    return bool(done is not None and not done.is_set())


def _error(send, text: str) -> None:
    try:
        send(frames.encode_error(text))
    except (OSError, ValueError):
        pass
