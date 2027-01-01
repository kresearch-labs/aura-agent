"""An injectable-I/O ChatApp bound to an existing shared ChatRuntime.

The host owns a view and its terminal adapter, never another AgentLoop. Closing
it detaches rendering and input; the Runtimes registry and active turn remain
owned by their caller.
"""
from __future__ import annotations

import queue
import threading
import time

from ..tui import cells
from ..tui.app import ChatApp
from ..tui.keys import Key
from ..tui.term import TerminalAdapter

_STREAM_KINDS = {"content", "reasoning", "restart", "tool_call", "tool_writing"}


class _CanonicalAnswer(threading.Event):
    """A ChatApp overlay completion that answers the shared Requests record."""

    def __init__(self, requests, request_id: str, digest: str, slot: dict):
        super().__init__()
        self.requests = requests
        self.request_id = request_id
        self.digest = digest
        self.slot = slot

    def set(self):
        if not self.is_set():
            self.requests.answer(self.request_id, self.digest, self.slot.get("answer"))
        return super().set()


class _SharedChatApp(ChatApp):
    """ChatApp presentation with execution supplied by one ChatRuntime."""

    def __init__(self, *args, startup_commands=(), **kwargs):
        super().__init__(*args, **kwargs)
        self._startup_commands = tuple(startup_commands)
        self._moving = False               # Worktree was typed here
        note = getattr(self.runtime, "folder_note", "")
        if note:
            self.runtime.folder_note = ""
            self.events.put(("notice", "info", note))
        self._send_queue = queue.Queue()
        self._send_stop = threading.Event()
        self._send_thread = None

    def _wire(self) -> None:
        self.cancel = self.runtime.cancel
        self.running = self.runtime.running
        self._bus_stop = threading.Event()
        self._bus_sub = self.runtime.bus.subscribe()
        self._request_ids = set()
        for request in self.runtime.requests.open(self.runtime.chat_id):
            self._queue_request(request.id, request.kind, request.hash, request.payload)
        self._bus_thread = threading.Thread(
            target=self._read_bus, daemon=True,
            name=f"aura-tui-view-{self.runtime.chat_id}")
        self._bus_thread.start()
        self._send_thread = threading.Thread(
            target=self._send_loop, daemon=True,
            name=f"aura-tui-input-{self.runtime.chat_id}")
        self._send_thread.start()
        if self.runtime.authorization_pending:
            # Activation waits on the canonical Requests record. Only the view's
            # event loop can answer it, so never block _wire or host binding.
            threading.Thread(
                target=self.runtime.activate_authorization, daemon=True,
                name=f"aura-tui-authorization-{self.runtime.chat_id}").start()
        for command in self._startup_commands:
            self.submit(command)

    def _send_loop(self) -> None:
        while not self._send_stop.is_set() or not self._send_queue.empty():
            try:
                text = self._send_queue.get(timeout=0.05)
            except queue.Empty:
                continue
            try:
                self._deliver(text)
            finally:
                self._send_queue.task_done()

    def _deliver(self, text: str) -> None:
        if text.split()[:1] == ["/worktree"]:
            self._moving = True
        try:
            result = self.runtime.send(text)
            stripped = text.strip()
            if stripped.startswith("/") and not stripped.startswith("//"):
                self.events.put(("shared_command_result", stripped, result))
        except Exception as error:  # noqa: BLE001 - display a failed submission
            self.events.put(("shared_send_error", text, error))

    def _read_bus(self) -> None:
        while not self._bus_stop.is_set():
            try:
                event = self._bus_sub.get(timeout=0.05)
            except queue.Empty:
                continue
            if event.chat != self.runtime.chat_id:
                continue
            self._translate(event.kind, event.data)

    def _queue_request(self, request_id: str, kind: str, digest: str,
                       payload: dict) -> None:
        if request_id in self._request_ids:
            return
        self._request_ids.add(request_id)
        slot = {"answer": "" if kind != "approval" else "deny"}
        slot["done"] = _CanonicalAnswer(
            self.runtime.requests, request_id, digest, slot)
        if kind == "approval":
            self.events.put(("shared_request", "approval", payload, slot, request_id))
        elif kind == "secret":
            prompt = str(payload.get("prompt") or payload.get("question") or "secret")
            self.events.put(("shared_request", "secret", prompt, slot, request_id))
        else:
            self.events.put((
                "shared_request", "clarify", str(payload.get("question", "")), slot,
                request_id, list(payload.get("options") or []), bool(payload.get("multi"))))

    def _translate(self, kind: str, data) -> None:
        if kind == "request_open":
            self._queue_request(str(data["id"]), str(data["kind"]),
                                str(data["hash"]), dict(data.get("payload") or {}))
        elif kind == "request_closed":
            self.events.put(("shared_request_closed", str((data or {}).get("id", ""))))
        elif kind in _STREAM_KINDS:
            self.events.put(("stream", kind, data))
        elif kind == "user_message":
            self.events.put(("shared_user", data))
        elif kind == "turn_start":
            self.events.put(("shared_turn_start", data))
        elif kind == "turn_done":
            self.events.put(("shared_turn_done", data))
        elif kind == "shell_started":
            self.events.put(("shared_shell_started", data))
        elif kind == "shell_done":
            self.events.put(("shared_shell_done", data))
        elif kind == "side_answer":
            asked, data = getattr(self, "_side_asked", None), data or {}
            if asked == data.get("question"):       # Only the window that asked shows it
                self.events.put(("btw_done", asked, data.get("answer", ""), data.get("error", "")))
        elif kind == "review":
            if (data or {}).get("text"):
                self.events.put(("look_done", str(data["text"])))
        elif kind == "notice":
            self.events.put(("notice", (data or {}).get("level", "info"),
                             str((data or {}).get("text", ""))))
        elif kind == "chat_meta" and "copy" in (data or {}):
            self.events.put(("shared_moved", data))
        else:
            self.events.put(("event", kind, data))

    def on_ui_event(self, ev: tuple) -> None:
        kind = ev[0]
        if kind == "shared_command_result":
            self._moving = False
            self._present_command_result(ev[1], ev[2])
        elif kind == "shared_moved":
            # The chat went into (or out of) its separate copy: this view follows.
            # Asked for here, the command's own answer does it, with its words.
            if not self._moving:
                copy = str(ev[1].get("copy") or "")
                self.say(["  " + (f"this chat now works in the separate copy {copy}" if copy
                                  else "this chat works in your project folder again")])
                self.next_runtime_id = self.runtime.chat_id
                self.quit = True
        elif kind == "shared_send_error":
            self.say(cells.notice_cell(f"couldn't send {ev[1]}: {ev[2]}",
                                       self.s, self.cw, "err"))
        elif kind == "shared_request":
            request_kind, slot, request_id = ev[1], ev[3], ev[4]
            if request_kind == "clarify":
                native = ("clarify", ev[2], ev[5], slot, ev[6])
            else:
                native = (request_kind, ev[2], slot)
            super().on_ui_event(native)
            if self.overlay is not None:
                self.overlay["_request_id"] = request_id
        elif kind == "shared_request_closed":
            if self.overlay is not None and self.overlay.get("_request_id") == ev[1]:
                self.overlay = None
        elif kind == "shared_user":
            self.say(cells.user_cell(str((ev[1] or {}).get("text", "")),
                                     self.s, self.cw, time.strftime("%H:%M")))
        elif kind == "shared_turn_start":
            self.running = True
            self.activity = "thinking"
            self.turn_t0 = time.monotonic()
            self.turn_tools = self.turn_steps = 0
            self.turn_tokens = [0, 0]
            self.last_answer = self.pend_text = self.reasoning = ""
        elif kind == "shared_turn_done":
            from . import chat_marks
            chat_marks.drop(self.eng, self.runtime.chat_id, "fresh")     # Read here
            self._shared_turn_done(ev[1] or {})
        elif kind == "shared_shell_started":
            data = ev[1] or {}
            self.turn_t0 = time.monotonic()
            self.say(["", self.s("tool_exec", "!", bold=True) + " "
                      + self.s("strong", str(data.get("cmd", "")))])
        elif kind == "shared_shell_done":
            data = ev[1] or {}
            self._shell_done(str(data.get("cmd", "")), str(data.get("out") or ""),
                             data.get("err"), _record=False)
        else:
            super().on_ui_event(ev)

    def submit(self, text: str) -> None:
        if text.strip().lower().startswith("/btw "):
            self._side_asked = text.strip().split(maxsplit=1)[1].strip()
        stripped = text.strip()
        if not stripped:
            return
        self._wakes = 0
        is_command = stripped.startswith("/") and not stripped.startswith("//")
        is_shell = stripped.startswith("!") and len(stripped) > 1
        # Prompt submission is a bounded ChatRuntime lock/queue operation. While
        # a turn is running, put it on the canonical queue before ChatApp's
        # Ctrl+Enter/Up handlers even if a command/shell occupies the worker.
        # Otherwise retain FIFO behind startup commands; only commands/shells
        # need the worker for potentially interactive or long-running work.
        if (not is_command and not is_shell
                and (self.runtime.running or not self._send_queue.unfinished_tasks)):
            self._deliver(text)
        else:
            self._send_queue.put(text)

    def _editor_key(self, k: Key) -> None:
        if (k.id in ("up", "ctrl+p") and self.vim is None
                and not self.editor.text
                and not (self.popup and not self.pop_hidden)
                and (self.runtime.pending or self.runtime.queued)):
            last = self.runtime.take_back()
            if last is not None:
                self.editor.set(last)
                self.flash("took back your last message")
                return
        super()._editor_key(k)

    def _present_command_result(self, line: str, result: dict) -> None:
        self.say([self.s("faint", self.s.g("arrow") + " " + line)])
        action = result.get("action")
        if action == "quit" or result.get("exit"):
            self.exit_requested = True
            self.quit = True
            return
        if action in {"keys", "transcript", "setup", "copy", "focus", "look", "clear"}:
            ChatApp.run_command(self, line)
            return
        if result.get("switch_chat_id"):
            self.next_runtime_id = result["switch_chat_id"]
            self.quit = True
        rendered = []
        for row in result.get("lines") or []:
            text = str(row.get("text", ""))
            spans = sorted(row.get("spans") or [], key=lambda span: span["from"])
            pos = 0
            chunks = []
            for span in spans:
                start, end = int(span["from"]), int(span["to"])
                chunks.append(text[pos:start])
                chunks.append(self.s(str(span.get("role") or "text"), text[start:end]))
                pos = end
            chunks.append(text[pos:])
            rendered.append("".join(chunks))
        self.say(rendered)

    def interrupt(self) -> None:
        if not self.runtime.running:
            return
        self.runtime.stop()
        self.activity = "stopping"
        self.flash("stopping…")

    def _suspend(self) -> None:
        # A hosted view shares its process with every other face. Native
        # suspension belongs exclusively to AttachedTerminal's local process.
        return

    def _shared_turn_done(self, data: dict) -> None:
        final = str(data.get("content") or "")
        stopped = bool(data.get("stopped"))
        problem = data.get("error")
        if stopped or problem or not (final.strip() or self.pend_text.strip()):
            self._flush_answer()
        else:
            text, self.pend_text = (final if final.strip() else self.pend_text), ""
            self._show_answer(text)
        self.turn_tools = int(data.get("tools") or 0)
        self.turn_steps = int(data.get("steps") or 0)
        self.turn_tokens = list(data.get("tokens") or [0, 0])
        self.chat_tokens = list(data.get("chat_tokens") or self.chat_tokens)
        self.chat_cost = data.get("cost")
        parts = []
        if stopped:
            parts.append(self.s("warn", "stopped — tell Aura what to do instead"))
        if self.turn_tools:
            parts.append(f"{self.turn_tools} tool call{'s' if self.turn_tools != 1 else ''}")
        parts.append(cells.fmt_secs(float(data.get("secs") or 0)))
        if any(self.turn_tokens):
            parts.append(f"{self.s.g('up')}{cells.fmt_tokens(self.turn_tokens[0])} "
                         f"{self.s.g('down')}{cells.fmt_tokens(self.turn_tokens[1])}")
        if data.get("proof"):
            status = str(data["proof"])
            parts.append(self.s("ok", "checked: tests pass")
                         if status in ("proven", "tests_pass", "passed")
                         else self.s("warn", f"checked: {status.replace('_', ' ')}"))
        missing = list(data.get("missing") or [])
        if problem:
            from ..guided_errors import card_for_message
            for line in card_for_message(str(problem)).splitlines():
                self.say(cells.notice_cell(line, self.s, self.cw, "err"))
        if missing:
            parts.append(self.s("warn", "not written: " + ", ".join(missing)))
        self.say(cells.footer_cell(parts, self.s,
                                   ok=not problem and not stopped and not missing))
        self.running = False
        self.run_ended = time.monotonic()
        self.activity = self.reasoning = ""
        self._title(busy=False)

    # These are ChatRuntime services, not extra work for an individual view.
    def _check_endpoint(self) -> None:
        pass

    def _check_update(self) -> None:
        pass

    def _offer_move(self) -> None:
        pass

    def _title_later(self) -> None:
        pass

    def _background_wake(self) -> None:
        pass

    def _auto_review(self) -> None:
        pass

    def _machine_check(self) -> None:
        pass

    def _shutdown(self) -> None:
        self._send_stop.set()
        try:
            if hasattr(self, "_bus_stop"):
                self._bus_stop.set()
                self.runtime.bus.unsubscribe(self._bus_sub)
            super()._shutdown()
        finally:
            thread = getattr(self, "_bus_thread", None)
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=2)
            sender = self._send_thread
            if sender is not None and sender is not threading.current_thread():
                sender.join(timeout=2)


class TUIViewHost:
    """Run ChatApp against Runtimes with injected output, Key input and size."""

    def __init__(self, runtimes, chat=None, *, terminal=None, output=None,
                 keys=None, size=None, key_queue_size: int = 256,
                 task: str | None = None, startup_commands=()):
        self.runtimes = runtimes
        self.task = task
        self.startup_commands = tuple(startup_commands)
        self.runtime = chat if hasattr(chat, "send") else runtimes.open(chat)
        if terminal is None:
            if output is None:
                raise ValueError("output is required when no terminal is injected")
            terminal = TerminalAdapter(output, keys=keys, size=size,
                                       key_queue_size=key_queue_size)
        self.terminal = terminal
        self.app: _SharedChatApp | None = None
        self.error: BaseException | None = None
        self.exit_requested = False
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def _make_app(self) -> _SharedChatApp:
        rt = self.runtime
        return _SharedChatApp(
            eng=rt.eng, loop=rt.loop, m=rt.m, profile=rt.profile,
            session=rt.session, state=rt.state,
            open_session_settings=lambda _session: None,
            defaults_take=self.runtimes.defaults_take,
            version=self.runtimes.version, rewind=rt.rewind,
            term=self.terminal, runtime=rt, task=self.task,
            startup_commands=self.startup_commands)

    def run(self) -> int:
        try:
            while True:
                self.app = self._make_app()
                code = self.app.run()
                self.exit_requested = bool(
                    self.exit_requested or getattr(self.app, "exit_requested", False))
                next_id = getattr(self.app, "next_runtime_id", None)
                if not next_id:
                    return code
                destination = self.runtimes.get(next_id)
                if destination is None:
                    raise LookupError(f"selected chat is not open: {next_id}")
                self.runtime = destination
        except BaseException as error:
            self.error = error
            raise

    def start(self) -> "TUIViewHost":
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self
            self._thread = threading.Thread(target=self._run, daemon=True,
                                            name=f"aura-tui-host-{self.runtime.chat_id}")
            self._thread.start()
        return self

    def _run(self) -> None:
        try:
            self.run()
        except BaseException:
            # App failures remain observable through .error and .join().
            pass

    def feed(self, key: Key, block: bool = True, timeout=None) -> None:
        self.terminal.feed(key, block=block, timeout=timeout)

    def feed_text(self, text: str) -> None:
        self.terminal.feed_text(text)

    def close(self, timeout: float = 10.0) -> None:
        app = self.app
        if app is not None:
            app.quit = True
        try:
            self.terminal.feed(Key("resize"), block=False)
        except (queue.Full, AttributeError):
            pass
        self.join(timeout)

    def join(self, timeout: float | None = None) -> None:
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        if self.error is not None:
            raise RuntimeError("TUI view failed") from self.error
