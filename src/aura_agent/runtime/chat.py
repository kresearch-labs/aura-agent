"""One open chat: open/new/fork, send, queue, steer, stop, retry, commands, shell, settings.

Both faces sit on this: the terminal subscribes to the bus and draws, the app talks through
the API. Behavior parity with tui/app.py is by construction — the logic IS this module.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from ..tool_names import FILE_WRITERS
from . import chat_marks

# commands that are face actions, never dispatched to chat_commands (plan B.24)
FACE_ACTIONS = {
    "/keys": "keys", "/shortcuts": "keys",
    "/transcript": "transcript",
    "/setup": "setup",
    "/copy": "copy",
    "/focus": "focus",
    "/tui": "look", "/sidebar": "look", "/statusline": "look", "/vim": "look",
    "/theme": "look",
    "/exit": "quit", "/quit": "quit",
    "/clear": "clear",
}

def tool_switches(chat_on=frozenset(), chat_off=frozenset(), chat_auto=frozenset()) -> dict:
    """The tool-group switches as words: this chat's choice, else the saved one,
    else "auto" — sent when a task needs them, which is not "off". 'Find a way'
    has its own saved setting, on by default."""
    from ..find_way import on as find_way_on
    from ..toolsets import user_switches
    always, never, _everything = user_switches()
    out = {}
    for key, group in (("helper", "helpers"), ("web", "web"), ("findaway", "find")):
        usual = group in always or (group == "find" and find_way_on())
        out[key] = ("on" if group in chat_on else "off" if group in chat_off
                    else "auto" if group in chat_auto
                    else "off" if group in never else "on" if usual
                    else "off" if group == "find" else "auto")
    return out


class ChatRuntime:
    def __init__(self, runtimes, ref=None, task: str | None = None, *, _session=None,
                 _defer_features=False, _defer_grants=False,
                 _model_profile=None):
        from ..cli import build_agent

        self.runtimes = runtimes
        self.eng = Path(runtimes.eng)
        selected_profile = runtimes.profile_name if _model_profile is None else _model_profile
        if ref and _session is None:
            from .. import session_store
            path, _cands = session_store.resolve(self.eng, ref)
            if path is None:
                raise LookupError(f"no such chat: {ref}")
            _session = self._session_of(path)
        # The folder this chat works in: the project's, or its separate copy
        from .separate_copy import folder_for
        folder, gone = folder_for(self.eng, _session)
        self.folder_note = ""              # Said once, by whichever screen shows the chat first
        self.profile, self.m, self.loop = build_agent(self.eng, selected_profile, folder)
        # thinking.py already resolves an unset per-chat value through the
        # native model.thinking option. Surface that same effective default on
        # cold Runtime construction; saved session settings can still override
        # it during adoption without changing model/profile identity.
        if getattr(self.loop.llm.p, "thinking", None) is None:
            try:
                from ..options import get as _default_thinking
                self.loop.llm.p.thinking = _default_thinking("model.thinking")
            except Exception:  # noqa: BLE001 - retain the engine's auto fallback
                pass
        self.state: dict = {"steer_queue": [], "eng_name": self.eng.name,
                            "_proven_cache": 0}
        if _session is not None:
            self._adopt(_session, defer_features=_defer_features,
                        defer_grants=_defer_grants)
            if gone:
                _session.record_flags(copy="")
                self.folder_note = (f"the separate copy {gone} is gone — this chat works in "
                                    "your project folder again")
        else:
            from ..sessions import new_session
            session = new_session(self.eng / "sessions", task or "chat", lazy=True)
            self._adopt(session)

    @classmethod
    def from_parts(cls, runtimes, profile, m, loop, session, state) -> "ChatRuntime":
        """Wrap an agent someone else built (repl.chat's seam): the caller
        already chose the session and holds the state dict."""
        rt = cls.__new__(cls)
        rt.runtimes = runtimes
        rt.eng = Path(runtimes.eng)
        rt.profile, rt.m, rt.loop = profile, m, loop
        rt.state = state
        rt._adopt(session)
        return rt

    def _session_of(self, path):
        from ..sessions import Session
        return Session(path)

    def _adopt(self, session, defer_features: bool = False, defer_grants: bool = False) -> None:
        """Everything after the agent build: counters, chat hygiene, settings,
        the bus wiring and the pollers. Shared by both constructors."""
        self.cancel = threading.Event()
        self._lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._closed = False
        self._running = False
        self._thread: threading.Thread | None = None
        self._retiring_threads: set[threading.Thread] = set()
        self.queued: list[str] = []
        self.last_run: dict | None = None     # The last task's end line, for a reopened page
        self.pending: list[str] = []
        # Presentation-only identity for the Desktop queue projection. The
        # engine/CLI retain their original string lists and consumption rules.
        self._ui_queue_seq = 0
        self._ui_queue_items: list[dict] = []
        self._ui_next_item: dict | None = None
        self.later_cmds: list[str] = []
        self.orig_files: dict = {}
        self._look: dict | None = None       # The automatic review working beside the chat
        self.turn_orig: dict = {}            # The same, for the files this task touched
        self.changed: list[dict] = []        # {path, before, status} per edit, in order
        self.turn_t0 = 0.0
        self.turn_tools = 0
        self.turn_steps = 0
        self.turn_tokens = [0, 0]
        self.chat_tokens = [0, 0]
        self.chat_cost: float | None = None
        self.ctx_used = 0
        self._titling = False
        self._pending_before: tuple[str, str | None] = ("", None)
        self.authorization_pending = False
        self._authorization_activation_lock = threading.Lock()

        # --- chat hygiene: id, old trash out, the system line ---------------
        from .. import session_store
        self.session = session
        self.session.ensure_meta()
        try:
            from ..options import get as _tget
            session_store.empty_trash(self.eng,
                                      older_than_days=float(_tget("chats.trash_days")))
        except Exception:  # noqa: BLE001 - trash hygiene must never block a chat
            pass
        if not self.session.messages:
            from ..engine.loop import DEFAULT_SYSTEM
            self.session.append("system",
                                content=self.loop.cfg.system_prompt or DEFAULT_SYSTEM)
        self.chat_id = getattr(self.session, "id", self.session.path.stem)

        # per-chat settings: saved ones, else the profile defaults this Runtimes holds
        from .. import session_settings as _sset
        if self.runtimes._defaults is None:
            self.runtimes._defaults = _sset.capture(self.loop, self.state)
        saved = self.session.settings or self.runtimes._defaults
        self._feature_set = set(saved["features"]) if "features" in saved else None
        if saved.get("research") not in ("basic", "normal", "deep") \
                and getattr(self.loop, "research_mode", None) is None:
            from ..options import get as _rget
            self.loop.research_mode = _rget("research.mode")
        from ..features import for_chat
        with for_chat(self.switches):
            self.settings_notes = _sset.apply(
                self.loop, saved, self.eng, self.state,
                apply_features=not defer_features)
        self._restore_panel_tool_groups(saved)
        _sset.remember(self.loop, self.session, self.state,
                       self._feature_set if defer_features else None)
        self._remember_panel_tool_groups(saved)
        # /sandbox is a chat preference. An explicitly saved chat choice wins;
        # otherwise a permanent sandbox.required setting is the cold default.
        if "sandbox_box" not in (self.session.chat_state or {}):
            try:
                from ..options import get as _sandbox_default
                self.m.sandbox_on = bool(_sandbox_default("sandbox.required"))
            except Exception:  # noqa: BLE001 - retain the engine's safe default
                pass
        self.m.chat_state_rec = self.session.record_chat_state
        # This is the fresh mediator/session-settings baseline, not permissions
        # re-armed from chat_state below. Rewinding before those grants must not
        # inherit them from the reopened session's current authorization state.
        from ..chat_state import capture_authorization, restore_authorization
        self._authorization_baseline = capture_authorization(self.m)

        restored = restore_authorization(
            self.m, self.session, self._authorization_baseline,
            confirm=lambda _heads: True,
            rewind=False)
        self.authorization_pending = bool(restored["pending"])
        self.settings_notes.extend(restored["notes"])

        self._wire_events()
        native_usage = getattr(self.session, "native_usage", None)
        native_chat = native_usage() if callable(native_usage) else None
        if isinstance(native_chat, dict):
            self.chat_tokens = [int(native_chat.get("prompt") or 0),
                                int(native_chat.get("completion") or 0)]
        self._log = None
        try:
            from ..eventlog import EventLog
            self._log = EventLog(self.eng)
        except Exception:  # noqa: BLE001
            pass
        threading.Thread(target=self._check_endpoint, daemon=True,
                         name=f"aura-ep-{self.chat_id}").start()
        threading.Thread(target=self._check_update, daemon=True,
                         name=f"aura-upd-{self.chat_id}").start()

    # ------------------------------------------------------------ wiring --
    def _wire_events(self) -> None:
        loop = self.loop

        def on_event(kind, data):
            if self._log is not None:
                try:
                    self._log(kind, data)
                except Exception:  # noqa: BLE001 - the log never eats a turn
                    pass
            if kind == "tool_start" and isinstance(data, dict):
                tool = data.get("tool")
                p0 = str((data.get("args") or {}).get("path", ""))
                if tool in FILE_WRITERS and p0:
                    # a file's content before this chat changes it — diff baseline
                    if p0 not in self.orig_files:
                        try:
                            self.orig_files[p0] = (self.workspace / p0).read_text(
                                encoding="utf-8", errors="replace")
                        except OSError:
                            self.orig_files[p0] = None
                    self._pending_before = (p0, None)
                    try:
                        self._pending_before = (p0, (self.workspace / p0).read_text(
                            encoding="utf-8", errors="replace"))
                    except OSError:
                        pass
                    self.turn_orig.setdefault(p0, self._pending_before[1])
            if kind == "tool_done" and isinstance(data, dict):
                tool = data.get("tool")
                if tool in FILE_WRITERS:
                    p = str((data.get("args") or {}).get("path", ""))
                    before = getattr(self, "_pending_before", (p, None))[1]
                    if data.get("status") == "ok":
                        self.changed.append({"path": p, "before": before,
                                             "status": "ok"})
            if kind == "llm_start":
                self.turn_steps += 1
            elif kind == "tool_start":
                self.turn_tools += 1
            elif kind == "llm_done":
                data = data or {}
                u = data.get("usage") or {}
                pt = int(u.get("prompt_tokens") or 0)
                ct = int(u.get("completion_tokens") or 0)
                native_turn = data.get("turn_usage")
                native_chat = getattr(self.loop, "chat_usage", None)
                if isinstance(native_turn, dict):
                    self.turn_tokens = [int(native_turn.get("prompt") or 0),
                                        int(native_turn.get("completion") or 0)]
                else:
                    self.turn_tokens[0] += pt
                    self.turn_tokens[1] += ct
                if isinstance(native_chat, dict):
                    self.chat_tokens = [int(native_chat.get("prompt") or 0),
                                        int(native_chat.get("completion") or 0)]
                else:
                    self.chat_tokens[0] += pt
                    self.chat_tokens[1] += ct
                try:
                    from .. import model_facts as _MF
                    c = _MF.call_cost(_MF.model_key(self.loop.llm.p.base_url,
                                                    self.loop.llm.p.model), u)
                    if c is not None:
                        self.chat_cost = (self.chat_cost or 0.0) + c
                except Exception:  # noqa: BLE001 - no price → no cost line (rule)
                    pass
            elif kind == "ctx_state" and isinstance(data, dict):
                self.ctx_used = int(data.get("used") or 0)
                data = {**data, "total": self.context_numbers()["total"]}
            if kind == "steer" and isinstance(data, dict):
                data = self._ui_steer_event(data)
            if kind in ("tool_start", "tool_done") and isinstance(data, dict):
                from ..tui.cells import step_ended, step_words
                name, args = str(data.get("tool") or ""), data.get("args") or {}
                data = {**data, "words": list(step_words(name, args))}
                if kind == "tool_done":
                    data["ended"] = step_ended(name, args, str(data.get("status") or ""),
                                               data.get("result"))
            self.bus.publish(self.chat_id, kind, data)

        loop.on_event = on_event

        def to_screen(kind, data):
            if kind == "tool_writing":
                from ..tui.cells import writing_words
                data = {**data, "words": writing_words(str(data.get("name") or ""), data)}
            self.bus.publish(self.chat_id, kind, data)

        loop.stream_sink = to_screen
        loop.sink_buffers = True        # The page replaces an answer the final check corrects
        loop.runs_later = True          # _ui_steer_event keeps them waiting
        # snapshot attribution: the fs writers stamp (chat, step) on every
        # shadow snapshot — the loop's own _step counter gives the step
        loop.snap_chat = self.chat_id
        self.m.loop = loop          # The fs closures read loop.snap_chat/_step
        self._wrap_fs_annotation()
        self.m.approver = self._approver
        self.m.asker = self._asker
        self.m.secret_asker = self._secret_asker
        self.m.login_asker = self._login_asker
        self.loop.llm.cancel_event = self.cancel

    @property
    def bus(self):
        return self.runtimes.bus

    @property
    def requests(self):
        return self.runtimes.requests

    @property
    def workspace(self) -> Path:
        return Path(getattr(self.loop, "workspace", None) or self.eng)

    @property
    def running(self) -> bool:
        return self._running

    def live_snapshot(self) -> dict:
        """Authoritative transient state captured before following this Bus.

        These values never replace Session history: they are the current execution
        state and queue presentation, not a second serialized chat record.
        """
        with self._lock:
            return {
                "running": bool(self._running),
                "reviewing": self._look is not None,
                "stopping": (bool(self.state.get("killed"))
                             or self.cancel.is_set()),
                "authorization_pending": bool(self.authorization_pending),
                "turn_tokens": list(self.turn_tokens),
                "chat_tokens": list(self.chat_tokens),
                "queue": [self._ui_queue_data(item, position=position)
                          for position, item in enumerate(self._ui_queue_items)],
                "cursor": self.bus.cursor(),
            }

    # ------------------------------------------------------- engine asks --
    def _approval_card(self, req: dict) -> dict:
        """The request with what the terminal's card shows: the action in plain
        words, its risk, and what will change in the file."""
        from ..approvals import _GRADE_WORDS
        from ..tui.cells import tool_title
        card = dict(req)
        tool, args = str(req.get("tool") or ""), req.get("args") or {}
        verb, target = tool_title(tool, args)
        card["words"] = req.get("heading") or verb.lower()
        card["kind"] = _GRADE_WORDS.get(str(req.get("grade") or ""), "")
        card["shown_target"] = target or str(req.get("target") or "")
        full = card.pop("preview_args", None) or args
        if tool in ("edit_file", "write_file"):
            path = str(full.get("path") or "")
            try:
                now = (self.workspace / path).read_text(encoding="utf-8")
            except (OSError, ValueError):
                now = None
            old = str(full.get("old_string") or full.get("old") or "")
            new = str(full.get("new_string") or full.get("new") or "")
            if tool == "write_file":
                before, after = now or "", str(full.get("content") or "")
            elif now is not None and old and old in now:
                before, after = now, now.replace(old, new, 1)
            else:
                before, after = old, new
            import difflib
            lines = list(difflib.unified_diff(before.splitlines(), after.splitlines(),
                                              lineterm="", n=1))[2:]
            card["diff"] = [ln[:300] for ln in lines if not ln.startswith("@@")][:200]
        return card

    def _approver(self, req: dict) -> str:
        shown = self._approval_card(req)
        while True:
            ans = self.requests.ask(self.chat_id, "approval", shown, default="deny")
            if isinstance(ans, dict):
                if ans.get("reason"):
                    req["deny_reason"] = ans["reason"]
                ans = ans.get("choice", "deny")
            if ans != "other":
                return str(ans)
            # "Use another folder…": the computer's own folder window. Closed
            # without a folder, the question is still open
            from ..outside import pick_folder
            try:
                to = pick_folder(title="Where should Aura save this?")
            except Exception:                          # noqa: BLE001 - no window here
                to, shown = None, {**shown, "no_window": True}
            if to:
                return f"redirect:{to}"

    def _asker(self, question: str, options: list, multi: bool = False, free: bool = False):
        return self.requests.ask(
            self.chat_id, "question",
            {"question": question,
             "options": [str(o) for o in (options or [])],
             "multi": bool(multi), "free": bool(free)},
            default="")

    def _secret_asker(self, prompt: str) -> str:
        return str(self.requests.ask(self.chat_id, "secret", {"prompt": prompt},
                                     default=""))

    def _login_asker(self, site: str, plain_http: bool = False) -> dict:
        """One card for a sign-in: user name, password, optional code secret."""
        import json
        answer = self.requests.ask(
            self.chat_id, "secret",
            {"prompt": f"Aura needs your login for {site}", "login": site,
             "plain_http": bool(plain_http)}, default="")
        try:
            got = json.loads(str(answer or ""))
        except ValueError:
            got = None
        if isinstance(got, dict):
            return got
        # answered from a terminal window on the same chat: only a password came
        if not answer:
            return {}
        return {"user": str(self._asker(f"Your user name or email on {site}?", [], free=True) or ""),
                "password": str(answer)}

    def activate_authorization(self) -> dict:
        """Run a deferred destination question only after the UI selected it."""
        from ..chat_state import restore_authorization
        with self._authorization_activation_lock:
            if not self.authorization_pending:
                return {"ok": True, "activated": False,
                        "carried_over": False, "authorization_pending": False}
            # Cold authorization is intentionally activated on the caller's
            # thread, not through a new engine turn. Permit it while idle, but
            # never let a running stopped chat override Stop's closed scope.
            with self._lock:
                if not self._running:
                    self.requests.reopen_chat(self.chat_id)
            restored = restore_authorization(
                self.m, self.session, self._authorization_baseline,
                confirm=lambda _heads: True, rewind=False)
            self.authorization_pending = False
            carried = restored["clear"] is None
            return {"ok": True, "activated": carried,
                    "carried_over": carried, "authorization_pending": False}

    # ------------------------------------------------------------ checks --
    def _check_endpoint(self) -> None:
        try:
            from ..setup import _fetch_models
            p = self.loop.llm.p
            ok, _models, err, code = _fetch_models(p.base_url, p.api_key)
            if not ok:
                why = ("needs an API key" if code in (401, 403) else "isn't answering")
                self.bus.publish(self.chat_id, "notice",
                                 {"level": "warn",
                                  "text": f"the model server {why} — check Models"})
        except Exception:  # noqa: BLE001
            pass

    def _check_update(self) -> None:
        try:
            from ..updater import daily_notice
            line = daily_notice()
            if line:
                self.bus.publish(self.chat_id, "update", {"text": line})
        except Exception:  # noqa: BLE001
            pass

    def send(self, text: str, attachments: list[dict] = ()) -> dict:
        """The box. '/' → command, '!' → shell, running → steer/pending, else a turn."""
        stripped = text.strip()
        if not stripped and not attachments:
            return {"queued": False, "ignored": True}
        from ..tui import history as _hist
        try:
            _hist.append(self.eng, text)
        except Exception:  # noqa: BLE001 - history must never block a send
            pass
        if stripped.startswith("/") and not stripped.startswith("//"):
            return self.run_command(stripped)
        if stripped.startswith("!") and len(stripped) > 1:
            return self.run_shell(stripped[1:].strip())
        queued = self._queue_running(stripped)
        if queued is not None:
            return queued
        self._prepare_attachments(stripped, attachments)
        n = len([m for m in self.session.messages if m.get("role") == "user"]) + 1
        while True:
            started = self.start_turn(self._prepared_text or stripped)
            if started is None:
                return {"ok": False, "reason": self._why_not_started()}
            if started:
                break
            queued = self._queue_running(stripped)
            if queued is not None:
                return queued
        return {"queued": False, "turn": n}

    def _ui_queue_add(self, text: str, kind: str) -> dict:
        self._ui_queue_seq += 1
        item = {"id": f"{self.chat_id}:q{self._ui_queue_seq}", "text": text,
                "kind": kind}
        self._ui_queue_items.append(item)
        return item

    @staticmethod
    def _ui_queue_data(item: dict, kind: str | None = None, **extra) -> dict:
        text = item["text"]
        return {"kind": kind or item["kind"], "queue_id": item["id"],
                # Keep the legacy preview intact; full_text is the exact value
                # shared by acknowledgement, consumption and take-back frames.
                "text": text[:120], "full_text": text, **extra}

    def _ui_queue_remove(self, item: dict) -> None:
        # Identity, not string equality: two intentional equal prompts are two
        # separate queue entries and exactly one can be consumed or taken back.
        for index, current in enumerate(self._ui_queue_items):
            if current is item:
                self._ui_queue_items.pop(index)
                return

    def _ui_queue_take(self, text: str, kind: str) -> dict | None:
        for item in reversed(self._ui_queue_items):
            if item["kind"] == kind and item["text"] == text:
                self._ui_queue_remove(item)
                return item
        return None

    def _ui_queue_next(self, text: str) -> dict | None:
        for item in self._ui_queue_items:
            if item["kind"] == "pending" and item["text"] == text:
                self._ui_queue_remove(item)
                return item
        return None

    def _ui_queue_migrate_steer(self) -> None:
        for item in self._ui_queue_items:
            if item["kind"] == "steer":
                item["kind"] = "pending"

    def _ui_steer_event(self, data: dict) -> dict:
        consumed = data.get("items")
        if not isinstance(consumed, list):
            return data
        with self._lock:
            queue_ids = []
            for entry in consumed:
                text = entry.get("text") if isinstance(entry, dict) else None
                item = next((item for item in self._ui_queue_items
                             if item["kind"] == "steer" and item["text"] == text), None)
                if entry.get("kind") == "later" and text:
                    # a separate request: it keeps waiting and runs after this task
                    self.pending.append(text)
                    if item is not None:
                        item["kind"] = "pending"
                    continue
                if item is not None:
                    queue_ids.append(item["id"])
                    self._ui_queue_remove(item)
            return {**data, "queue_ids": queue_ids} if queue_ids else data

    def _queue_running(self, text: str) -> dict | None:
        with self._lock:
            if not self._running:
                return None
            if self.pending:
                self.pending.append(text)
                n = len(self.pending) - 1
                kind = "pending"
                item = self._ui_queue_add(text, kind)
                data = self._ui_queue_data(item, waiting=n)
                result = {"queued": True, "as": kind, "waiting": n}
            else:
                self.queued.append(text)
                self.state.setdefault("steer_queue", []).append(text)
                kind = "steer"
                item = self._ui_queue_add(text, kind)
                data = self._ui_queue_data(item)
                result = {"queued": True, "as": kind}
        self.bus.publish(self.chat_id, "queue", data)
        return result

    # set by _prepare_attachments for send() to use as the turn text
    _prepared_text: str | None = None

    def _prepare_attachments(self, text: str, attachments) -> None:
        self._prepared_text = None
        if not attachments:
            return
        from .. import attach as A
        gov = getattr(self.loop, "governor", None)
        free = max(0, gov._usable() - (self.ctx_used or 0)) if gov and gov.ctx else 0
        told: list[str] = []
        imgs: list[str] = []
        extra: list[str] = []

        def aside(name: str, what: str, body: str) -> str:
            p = A.save_aside(self.eng, self.chat_id, name, body)
            try:
                self.m.outside_exact.add(p.resolve())   # The model may read exactly this
            except Exception:  # noqa: BLE001
                pass
            told.append(f"{what}: too big for this message (~{A.tokens(body):,} tokens) — "
                        "saved with the chat; Aura reads the parts it needs")
            return A.aside_ref(p, what, body)

        for att in attachments:
            name = att.get("name", "attachment")
            if "text" in att:                            # A big paste, saved as a chip
                body = att["text"]
                if free and A.tokens(body) > free * A.BIG_SHARE:
                    extra.append(aside(name, name, body))
                else:
                    extra.append(f"[{name}]\n```\n{body}\n```")
                continue
            path = att.get("path")
            if not path:
                continue
            d = A.describe(Path(path))
            d["name"] = att.get("name") or d["name"]
            try:
                self.m.outside_exact.add(Path(path).resolve())   # The model may open this file
            except Exception:  # noqa: BLE001
                pass
            if d["kind"] == "image":
                imgs.append(path)
                extra.append(f"[image: {d['name']}]")
            elif d["ok"] and d["text"]:
                if free and A.tokens(d["text"]) > free * A.BIG_SHARE:
                    extra.append(aside(Path(path).stem,
                                       f"file {d['name']} ({d['note']})", d["text"]))
                else:
                    extra.append(f"[file {d['name']} — {d['note']} · {path}]\n"
                                 f"```\n{d['text']}\n```")
                    told.append(f"{d['name']}: {d['note']}")
            else:
                extra.append(f"[file {d['name']} ({d['size']}) — {d['note']} · {path}]")
                told.append(f"{d['name']}: {d['note']}")
        if imgs:
            self.loop.pending_images = \
                list(getattr(self.loop, "pending_images", None) or []) + imgs
        for line in told:
            self.bus.publish(self.chat_id, "notice", {"level": "info", "text": line})
        if extra:
            self._prepared_text = text + "\n" + "\n".join(extra) if text else "\n".join(extra)

    # ------------------------------------------------------------ turns ---
    def _wrap_fs_annotation(self) -> None:
        """Post-call annotation over the engine's fs dispatcher: after each
        write/edit, the bare <sha> dir the engine just made is renamed to
        <seq>-<sha> and stamped with (chat, step). DATA-only glue — the
        engine's own code stays byte-identical to the 0.3.2 zip."""
        import json as _json
        from .. import shadow_bridge as SB
        from ..tool_names import WRITE_FILE, EDIT_FILE
        m = self.m
        if not hasattr(m, "_fs"):
            return
        fs_inner = dict(m._fs)
        eng = Path(self.eng)

        def bare_dirs():
            sh = SB._shadow_dir(eng)
            if not sh.exists():
                return set()
            return {d for d in sh.iterdir()
                    if d.is_dir() and "-" not in d.name and d.name != "blobs"}

        def annotated(inner):
            def call(a):
                seen_before = bare_dirs()
                result = inner(a)
                try:
                    shadow = SB._shadow_dir(eng)
                    fresh = sorted(bare_dirs() - seen_before)
                    chat = getattr(self.loop, "snap_chat", "") or ""
                    step = int(getattr(self.loop, "_step", 0) or 0)
                    for d in fresh:
                        sha = d.name
                        seq = SB._next_seq(shadow)
                        nd = shadow / f"{seq}-{sha}"
                        try:
                            d.rename(nd)
                            mp = nd / "meta.json"
                            meta = _json.loads(mp.read_text(encoding="utf-8")) \
                                if mp.exists() else {}
                            meta["chat"] = chat
                            meta["step"] = step
                            meta["seq"] = seq
                            meta.setdefault("sha", sha)
                            mp.write_text(_json.dumps(meta, indent=1),
                                          encoding="utf-8")
                        except (OSError, ValueError):
                            continue
                except Exception:          # noqa: BLE001 - annotation never eats a write
                    pass
                return result
            return call

        for tool in (WRITE_FILE, EDIT_FILE, "notebook_edit", "make_office_file"):
            if tool in fs_inner:
                m._fs[tool] = annotated(fs_inner[tool])

    # ------------------------------------------------------------ turns ---
    def _why_not_started(self) -> str:
        flag = self.eng / ".kill"
        return (f"Aura is stopped in this project by a stop file. Delete it to go on: {flag}"
                if flag.exists() else "this chat is closed")

    def start_turn(self, text: str, shown: str = "", work=None) -> bool | None:
        """shown: what the chat shows for it (a command's task goes to the model only).
        work: run this instead of a model turn (/review), with the same stop and queue."""
        # Commit the entire startup, including Thread.start, before close can
        # snapshot the worker. Close marks this executor terminal while holding
        # the same per-chat lock, then stops/joins without holding either lock.
        with self._lifecycle_lock:
            if self._closed:
                return None
            return self._start_turn(text, shown, work)

    @staticmethod
    def _shown(text: str) -> dict:
        from ..attach import shown
        words, files = shown(text)
        return {"text": words, **({"attachments": files} if files else {})}

    def _start_turn(self, text: str, shown: str = "", work=None) -> bool | None:
        if self.state.get("killed") and (self.eng / ".kill").exists():
            self.bus.publish(self.chat_id, "notice",
                             {"level": "warn",
                              "text": f"the stop flag is set — remove {self.eng / '.kill'}"
                                      " to run tasks"})
            return None
        # Reservation and the running-state check are atomic. Idle senders may
        # prepare attachments concurrently, but only one can own this turn.
        with self._lock:
            previous_running = self._running
            if self._running and self._thread is not threading.current_thread():
                return False
            self._running = True
            # The reset belongs to this ownership claim; a subsequent Stop must
            # remain the last writer for the engine and provider cancellation.
            self.cancel.clear()
            self.state["killed"] = False
            self.requests.reopen_chat(self.chat_id)
        # Kept with the message, so a reopened chat shows it too (not sent to the model)
        self.loop.task_shown = "" if work else shown
        shown = shown or text
        chat_marks.put(self.eng, self.chat_id, "working")
        if "@" in text:
            try:
                from ..onboard import expand_mentions
                text = expand_mentions(text, self.workspace)
            except Exception:  # noqa: BLE001
                pass
        self.bus.publish(self.chat_id, "user_message", self._shown(shown))
        try:
            from ..image_paste import image_paths, vision_note
            imgs = list(getattr(self.loop, "pending_images", None) or []) + \
                image_paths(text, self.workspace)
            if imgs:
                send, note = vision_note(self.loop)
                self.loop.pending_images = imgs if send else []
                self.bus.publish(self.chat_id, "notice", {"level": "info", "text": note})
        except Exception:  # noqa: BLE001
            pass
        try:
            from ..machine import aura_bytes
            self._mem_before = aura_bytes()
        except Exception:  # noqa: BLE001
            self._mem_before = None
        self.turn_t0 = time.monotonic()
        self.turn_tools = 0
        self.turn_steps = 0
        self.turn_tokens = [0, 0]
        previous_thread = self._thread
        self._thread = threading.Thread(target=self._turn_loop, args=(text, work),
                                        daemon=True, name=f"aura-turn-{self.chat_id}")
        if previous_thread is not None and previous_thread.is_alive():
            # A command may hand ownership forward before its worker returns.
            # Track that predecessor until close has joined its continuation.
            self._retiring_threads.add(previous_thread)
        try:
            self._thread.start()
        except BaseException:
            # The native start did not produce a live worker.
            with self._lock:
                self._thread = previous_thread
                self._running = (previous_running and previous_thread is not None
                                 and previous_thread.is_alive())
                if not self._running:
                    chat_marks.drop(self.eng, self.chat_id, "working")
            raise
        return True

    @property
    def switches(self):
        """This chat's own switches (features.Switches), made on first use."""
        from ..features import Switches
        return self.__dict__.setdefault("_switches", Switches())

    @property
    def _feature_set(self) -> set[str] | None:
        return self.switches.on

    @_feature_set.setter
    def _feature_set(self, on: set[str] | None) -> None:
        self.switches.on = on

    def _take_next_turn(self) -> tuple[str | None, bool]:
        """Select the next turn and finish under the same lock used by send()."""
        with self._lock:
            if self._thread is not threading.current_thread():
                return None, True
            text, back = None, []
            self._ui_next_item = None
            if self.state.get("killed"):
                # stopped means stopped: what was typed meanwhile is not sent —
                # it goes back into the box, as in the terminal
                back = self.pending + list(self.state.get("steer_queue", []))
                self.pending, self.queued, self._ui_queue_items = [], [], []
                self.state["steer_queue"] = []
            else:
                # _turn_end migrated the earlier steer queue. Include a send
                # accepted after that migration, before deciding to go idle.
                late = list(self.state.get("steer_queue", []))
                self.state["steer_queue"] = []
                self.queued = []
                self.pending = late + self.pending
                self._ui_queue_migrate_steer()
                text = self.pending.pop(0) if self.pending else None
                if text is not None:
                    self._ui_next_item = self._ui_queue_next(text)
            if back:
                self.bus.publish(self.chat_id, "queue",
                                 {"kind": "returned", "full_text": "\n\n".join(back)})
            if text is None and not self.later_cmds:
                self._running = False
                chat_marks.drop(self.eng, self.chat_id, "working")
                return None, True
            return text, False

    def _turn_loop(self, first_text: str, work=None) -> None:
        from ..sandbox_os import CHAT_STOP
        CHAT_STOP.set(self.cancel)               # A running command ends when THIS chat is stopped
        from ..features import CHAT
        CHAT.set(self.switches)
        try:
            self._one_turn(first_text, work)
            if not work:
                self._auto_review()
            while True:
                text, finished = self._take_next_turn()
                if finished:
                    return
                if text is None:
                    self._drain_deferred_commands()
                    continue
                next_item = self._ui_next_item
                self._ui_next_item = None
                data = (self._ui_queue_data(next_item, kind="next") if next_item is not None
                        else {"kind": "next", "text": text[:120]})
                self.bus.publish(self.chat_id, "queue", data)
                self.bus.publish(self.chat_id, "user_message", self._shown(text))
                self._one_turn(text)
                self._auto_review()
        finally:
            with self._lifecycle_lock:
                self._retiring_threads.discard(threading.current_thread())

    def _step_progress(self):
        """Tells this chat's screen what the running step is doing, at most
        twice a second and only when it changed."""
        said = {"text": "", "t": 0.0}

        def hears(text: str) -> None:
            now = time.monotonic()
            if text == said["text"] or now - said["t"] < 0.5:
                return
            said.update(text=text, t=now)
            self.bus.publish(self.chat_id, "step_progress", {"text": text})
        return hears

    def _one_turn(self, text: str, work=None) -> None:
        self.bus.publish(self.chat_id, "turn_start", {})
        self.turn_t0 = time.monotonic()
        self.turn_tools = 0
        self.turn_steps = 0
        self.turn_tokens = [0, 0]
        self.turn_orig = {}
        rec, err = None, None
        from ..stopping import PROGRESS_TO
        PROGRESS_TO.set(self._step_progress())
        try:
            rec = work() if work else self.loop.run(
                self.session, text, kill_check=lambda: bool(self.state.get("killed")),
                steer_queue=self.state.setdefault("steer_queue", []))
        except KeyboardInterrupt:
            err = "stopped"
        except Exception as e:  # noqa: BLE001 - the app shows the plain reason
            from ..problem_report import note_error
            note_error(e, "a task")
            err = str(e) or type(e).__name__
        self._turn_end(rec, err)

    def _plan_ready(self, rec) -> dict | None:
        """Plan mode ended with a plan: its file is made, and the app offers to
        start the work."""
        p = self.loop.draft_plan(self.session, getattr(rec, "content", None) or "")
        return {"title": p.title, "steps": len(p.steps), "phases": len(p.phases)} if p else None

    def _turn_end(self, rec, err) -> None:
        elapsed = time.monotonic() - self.turn_t0
        stopped = bool(self.state.get("killed")) or self.cancel.is_set()
        problem = err or (getattr(rec, "error", None) if rec is not None else None)
        if problem and "kill switch" in str(problem):
            problem = None
            stopped = True
        proof = getattr(rec, "proof", None) if rec is not None else None
        proof_status = proof.get("status") if isinstance(proof, dict) else None
        missing = list(getattr(rec, "gate_missing", None) or []) if rec is not None else []
        self._title_later()
        try:
            from ..last_state import update_last_state
            from ..finding_card import findings_snapshot
            _fs = findings_snapshot(self.eng)
            update_last_state(self.eng, {
                "last_session": self.session.path.name,
                "last_session_id": self.chat_id,
                "last_ts": (rec.receipt.get("finished_ts")
                            if (rec is not None and getattr(rec, "receipt", None)) else None),
                "findings_total": len(_fs),
                "findings_proven": sum(1 for f in _fs if f.get("proof")),
                "last_task": self.session.last_user_task() or "",
                "last_action": (rec.content or "")[:120] if rec else "",
            })
        except Exception:  # noqa: BLE001 - state maintenance must never kill a turn
            pass
        # everything typed for the task that it never read becomes its own turn,
        # in order (the terminal's pending rule)
        with self._lock:
            left = [m for m in self.state.get("steer_queue", [])]
            self.state["steer_queue"] = []
            self.queued = []
            self.pending = left + self.pending
            self._ui_queue_migrate_steer()
        try:
            from .. import session_settings
            session_settings.remember(self.loop, self.session, self.state)
        except Exception:  # noqa: BLE001
            pass
        self.last_run = {
            "ok": not problem and not stopped and not missing,
            "stopped": stopped,
            "error": str(problem) if problem else None,
            "tools": self.turn_tools,
            "steps": self.turn_steps,
            "secs": round(elapsed, 1),
            "tokens": list(self.turn_tokens),
            "chat_tokens": list(self.chat_tokens),
            "cost": self.chat_cost,
            "proof": proof_status,
            "missing": missing,
            "receipt": getattr(rec, "receipt_summary", None) if rec is not None else None,
            "report": list((getattr(rec, "receipt", None) or {}).get("report") or []),
            # App faces need this flag: a held answer has content but was never
            # streamed, so it must be appended at turn_done instead of dropped.
            "streamed": bool(getattr(rec, "streamed", True)) if rec is not None else False,
            "content": (getattr(rec, "content", None) or "") if rec is not None else "",
            "plan_ready": self._plan_ready(rec) if not problem and not stopped else None,
            "plan_done": getattr(self.m, "plan_finished", None),
            "mode": getattr(self.m, "mode", "act"),
        }
        if not stopped:                      # A window that shows it takes the mark away
            chat_marks.put(self.eng, self.chat_id, "fresh")
        self.bus.publish(self.chat_id, "turn_done", self.last_run)
        after = getattr(rec, "after", None)
        if after is not None and not stopped:
            threading.Thread(target=after, daemon=True, name="aura-after").start()
        self._drain_deferred_commands()
        self._machine_check()

    def _keep_command(self, line: str, text: str, markdown: bool = False,
                      review: bool = False) -> None:
        """A reopened chat shows it again; the model never reads it."""
        if text.strip():
            try:
                self.session.record_command(line, text, markdown, review)
            except Exception as e:  # noqa: BLE001 - the answer is on screen already
                from ..eventlog import log_swallowed
                log_swallowed("chat.keep_command", e)

    def _auto_review(self) -> None:
        """review.auto: a big change (or any, with 'always') gets a second look
        right after the task, beside the chat: the person goes on working, and
        what it found comes as its own card when Aura is free."""
        try:
            from .. import review as RV
            from ..options import get as _oget
            mode, changed = str(_oget("review.auto") or "big"), dict(self.turn_orig)
            end = self.last_run or {}
            if mode == "off" or not changed or end.get("stopped") or end.get("error") \
                    or getattr(self.m, "mode", "act") != "act" or self.cancel.is_set() or self._closed:
                return
            diff = RV.chat_diff(self.workspace, changed)
            if not RV.due(mode, diff):
                return
            files, lines = RV.size(diff)
            before = self._look
            if before is not None and before["thread"].is_alive():
                # The change went on before the last look was shown: one look at all of it
                before["stop"].set()
                changed = {**changed, **before["changed"]}
        except Exception:  # noqa: BLE001 - a review never breaks the chat
            return
        self.bus.publish(self.chat_id, "notice", {"asked": True, "text": (
            (f"A big change ({files} file{'s' if files != 1 else ''}, {lines} lines): " if mode == "big" else "")
            + "Aura gives it a second look now. You can go on working. Change this in Settings: "
              "review after a task.")})
        look = {"stop": threading.Event(), "changed": changed}
        look["thread"] = threading.Thread(target=self._second_look, args=(look,), daemon=True,
                                          name=f"aura-review-{self.chat_id}")
        self._look = look
        look["thread"].start()

    def _second_look(self, look: dict) -> None:
        """The review itself, on its own thread with its own stop."""
        from .. import review as RV
        from ..sandbox_os import CHAT_STOP
        stop, changed = look["stop"], look["changed"]
        CHAT_STOP.set(stop)
        from ..features import CHAT
        CHAT.set(self.switches)
        self.bus.publish(self.chat_id, "review", {"state": "start"})
        report = ""
        try:
            diff = RV.chat_diff(self.workspace, changed)
            try:
                report = RV.run(self.loop, self.m, self.eng, self.workspace, "",
                                changed=changed).get("report") or ""
            except Exception as e:  # noqa: BLE001 - a review never breaks the chat
                from ..problem_report import note_error
                note_error(e, "a review")
                report = f"The review couldn't run: {e}"
            while self._running and not stop.is_set():      # Never in the middle of an answer
                stop.wait(0.2)
            if stop.is_set() or self._closed:
                report = ""
            elif report and RV.chat_diff(self.workspace, changed) != diff:
                report = RV.MOVED_ON + report
            if report:
                self._keep_command("", report, markdown=True, review=True)
        finally:
            if self._look is look:           # Else a newer look took over: it says when it ends
                self._look = None
                self.bus.publish(self.chat_id, "review", {
                    "state": "done", "text": report, "found": RV.found_problems(report)})

    def _review(self, arg: str, changed: dict | None = None):
        """/review as the terminal runs it: a reading-only helper looks at what this
        chat changed (or what was named), then Aura offers to fix what it found."""
        from types import SimpleNamespace
        from .. import review as RV
        self.bus.publish(self.chat_id, "phase", {"name": "review"})
        res = RV.run(self.loop, self.m, self.eng, self.workspace, arg,
                     changed=dict(self.orig_files) if changed is None else changed)
        if self.cancel.is_set():
            return SimpleNamespace(content="", streamed=True)
        report = res.get("report") or ""
        if report:
            self._keep_command("" if changed is not None else f"/review {arg}".strip(), report,
                               markdown=True, review=True)

        def offer():
            yes = "Yes, fix them"
            if self._ctx_choose("Fix what the review found?",
                                [(yes, yes), ("No, leave them", "")]) != yes:
                return
            task = RV.FIX + report
            if self.start_turn(task, "Fix what the review found") is False:
                self.send(task)              # Something else started meanwhile: next in line

        return SimpleNamespace(content=report, streamed=False,
                               after=offer if RV.found_problems(report) else None)

    def _drain_deferred_commands(self) -> None:
        owner = threading.current_thread()
        while True:
            with self._lock:
                if self._thread is not None and self._thread is not owner:
                    return
                if not self.later_cmds:
                    return
                command = self.later_cmds.pop(0)
            source_chat = self.chat_id
            result = self.run_command(command, _deferred=True)
            self.bus.publish(source_chat, "command_result", {
                "deferred": True, "line": command, "result": result,
            })

    def _title_later(self) -> None:
        sess = self.session
        if getattr(sess, "title", "") or self._titling:
            return
        from ..notes import is_users_words, users_words
        first = next((users_words(m) for m in sess.messages if is_users_words(m)), "")
        if not first.strip():
            return
        self._titling = True

        def work():
            try:
                from ..helper import title_for
                t, who = title_for(first, main_llm=self.loop.llm)
                if t and not getattr(sess, "title", "") and sess is self.session \
                        and not self._closed:
                    sess.record_title(t, by=who)
                    self.bus.publish(self.chat_id, "chat_meta", {"title": t})
            except Exception:  # noqa: BLE001 - a title never breaks the chat
                pass
            finally:
                self._titling = False
        threading.Thread(target=work, daemon=True).start()

    def _machine_check(self) -> None:
        """After every task: low memory and Aura the cause → ask; low → note."""
        try:
            from .. import machine as M
            r = M.after_task(getattr(self, "_mem_before", None))
        except Exception:  # noqa: BLE001
            return
        if not r:
            return
        if not (r["aura_is_cause"] and r["programs"]):
            self.bus.publish(self.chat_id, "notice",
                             {"level": "warn", "text": r["words"]})
            return
        names = ", ".join(p["name"] for p in r["programs"][:4])
        pick = self.requests.ask(
            self.chat_id, "question",
            {"question": r["words"] + " Stop what Aura started?",
             "options": [f"Stop them — {names} (programs you asked to keep running stay)",
                         "Keep going"],
             "multi": False, "free": False},
            default="")
        if not str(pick).startswith("Stop them"):
            return
        stopped = []
        try:
            reg = getattr(self.m, "_procs", None)
            if reg is not None:
                reg.shutdown()
                stopped.append("background programs")
        except Exception:  # noqa: BLE001
            pass
        try:
            from ..tools import browser
            if browser._STATE.get("engine") is not None:
                browser.close()
                stopped.append("the browser")
        except Exception:  # noqa: BLE001
            pass
        try:
            from .. import lsp
            if lsp._CLIENTS:
                lsp.shutdown_all()
                stopped.append("language servers")
        except Exception:  # noqa: BLE001
            pass
        self.bus.publish(self.chat_id, "notice",
                         {"level": "ok",
                          "text": "stopped: " + (", ".join(stopped) or "nothing was running")
                                  + " — they start again when needed"})

    # ------------------------------------------------------ stop / steer --
    def stop(self) -> None:
        with self._lock:
            if not self._running:
                look = self._look
                if look is not None:         # Nothing else runs: Stop is for the review
                    look["stop"].set()
                return
            self.state["killed"] = True
            self.cancel.set()
            self.requests.close_chat(self.chat_id)
        self.bus.publish(self.chat_id, "stopping", {})

    def steer(self, text: str) -> dict:
        with self._lock:
            if not self._running:
                return {"ok": False, "reason": "not running"}
            self.queued.append(text)
            self.state.setdefault("steer_queue", []).append(text)
            item = self._ui_queue_add(text, "steer")
            data = self._ui_queue_data(item)
        self.bus.publish(self.chat_id, "queue", data)
        return {"ok": True, "queue_id": item["id"]}

    def take_back(self) -> str | None:
        with self._lock:
            kind = None
            last = None
            if self.pending:
                kind = "pending"
                last = self.pending.pop()
            elif self.queued:
                kind = "steer"
                last = self.queued.pop()
                try:
                    self.state.get("steer_queue", []).remove(last)
                except ValueError:
                    pass
            if last is None:
                return None
            assert kind is not None
            item = self._ui_queue_take(last, kind)
            data = (self._ui_queue_data(item, kind="take_back") if item is not None
                    else {"kind": "take_back", "text": last[:120], "full_text": last})
        self.bus.publish(self.chat_id, "queue", data)
        return last

    def retry(self) -> bool:
        """The last request again. False = it didn't start (something runs, the
        stop flag is set, or there is nothing to repeat)."""
        if self._running:
            return False
        from ..notes import is_users_words, users_words
        last = next((users_words(m) for m in reversed(self.session.messages)
                     if is_users_words(m)), "")
        return bool(last.strip() and self.start_turn(last))

    def rewind(self, seq: int) -> dict:
        snap = self.session.restore(seq)
        # Rewind is not only a transcript rewrite: approvals earned in the
        # abandoned tail must cease to authorize the next live tool call.
        from ..chat_state import restore_authorization
        restore_authorization(self.m, self.session, self._authorization_baseline,
                              confirm=lambda _heads: True, rewind=True)
        from ..last_state import rewind_honest_limits
        self.bus.publish(self.chat_id, "chat_meta", {"rewound": seq})
        return {"ok": True, "kept_in": Path(snap).name if snap else "",
                "limits": rewind_honest_limits()}

    # ---------------------------------------------------------- commands --
    def run_command(self, line: str, *, _deferred: bool = False) -> dict:
        # Reuse the CLI's merged-command routing and running-command authority.
        from ..command_registry import route
        from ..tui.app import RUNNING_OK as CLI_RUNNING_OK
        line = route(line)
        cmd = line.split()[0].lower()
        if cmd in FACE_ACTIONS:
            return {"action": FACE_ACTIONS[cmd], "lines": [], "task": None, "exit": False}
        # Stop, or closing the chat, turned its question cards off. A command typed
        # while nothing runs may ask again, exactly as a new message may.
        with self._lock:
            if not self._running and not self._closed:
                self.requests.reopen_chat(self.chat_id)
        if line.strip() == "/model":    # The app's own model list (search, what each can do)
            return {"action": "models", "lines": [], "task": None, "exit": False}
        if cmd == "/worktree":          # The chat itself moves: it can't run from inside the old one
            from .separate_copy import command
            return command(self, line.split()[1:])
        if cmd == "/btw" and len(line.split()) > 1:
            return self._side_question(line.split(maxsplit=1)[1].strip())
        from ..chat_commands import unknown
        if not _deferred and cmd not in CLI_RUNNING_OK and not unknown(self.eng, line):
            with self._lock:
                queued = self._running
                if queued:
                    self.later_cmds.append(line)
            if queued:
                self.bus.publish(self.chat_id, "queue",
                                 {"kind": "command", "text": f"{cmd} runs when this task ends"})
                return {"queued": True, "as": "later", "lines": [], "task": None, "exit": False}
        if cmd == "/review":
            arg = line.split(maxsplit=1)[1] if len(line.split()) > 1 else ""
            if arg.strip().lower() == "fix":
                from ..review import FIX, NO_REVIEW, last_report
                report = last_report(self.session)
                started = self.start_turn(FIX + report, line) if report else None
                return {"lines": [] if started else [{"text": self._why_not_started() if report
                                                      else NO_REVIEW, "spans": []}],
                        "task": line if started else None, "exit": False}
            started = self.start_turn(line, line, work=lambda: self._review(arg))
            return {"lines": [] if started else [{"text": self._why_not_started(), "spans": []}],
                    "task": line if started else None, "exit": False}
        from ..chat_commands import ChatContext, dispatch
        from . import capture as _cap
        ctx = ChatContext(
            eng=self.eng, loop=self.loop, m=self.m, profile=self.profile,
            session=self.session, state=self.state,
            ask=self._ctx_ask, choose=self._ctx_choose,
            show_context=self._show_context,
            # Session-changing commands only select a destination here. Its own
            # runtime applies its settings; never apply them to the source loop.
            open_session_settings=lambda _sess: None,
            defaults_take=self.runtimes.defaults_take, version=self.runtimes.version,
            rewind=self.rewind,
            extra={"ask_secret": self._secret_asker, "team_panel": lambda: False,
                   "set_theme": lambda name: False, "themes": lambda: [],
                   "current_theme": lambda: "", "chat_screen": False,
                   "stop": lambda: (self._running or self._look is not None) and (self.stop() or True)})
        self.bus.publish(self.chat_id, "command_echo", {"line": line})
        requested_chat_id = self.chat_id
        source, title = self.session, getattr(self.session, "title", "")
        try:
            from ..features import for_chat
            with for_chat(self.switches):
                res, lines = _cap.run_captured(dispatch, ctx, line)
        except Exception as e:  # noqa: BLE001 - match the terminal: say the failure
            from ..problem_report import note_error
            note_error(e, cmd)
            return {"lines": [{"text": f"{cmd} failed: {e}", "spans": [{"role": "err",
                    "from": 0, "to": len(str(e)) + len(cmd) + 9}]}],
                    "task": None, "exit": False}
        try:
            self.loop.llm.cancel_event = self.cancel
        except Exception:  # noqa: BLE001
            pass
        if getattr(self.session, "id", None) and self.session.id != self.chat_id:
            self.chat_id = self.session.id
        if getattr(source, "title", "") != title:        # Rename: the name at the top too
            self.bus.publish(requested_chat_id, "chat_meta", {"title": source.title})
        out = {"lines": lines, "task": None, "exit": bool(res.exit)}
        destination_id = getattr(ctx.session, "id", None)
        if not res.exit and not res.task and destination_id == requested_chat_id:
            self._keep_command(line, "\n".join(str(x.get("text") or "") for x in lines))
        if destination_id and destination_id != requested_chat_id:
            # Register the separately selected session on its canonical route
            # without rekeying the receiving runtime or replaying the command.
            destination = self.runtimes.register(ctx.session,
                                                 defer_authorization=True)
            out["switch_chat_id"] = destination.chat_id
            if destination.authorization_pending:
                out["authorization_pending"] = True
        if res.exit:
            out["action"] = "quit"
        elif res.task:
            if self.start_turn(res.task, res.shown or line) is None:
                out["lines"] = [*lines, {"text": self._why_not_started(), "spans": []}]
            else:
                out["task"] = res.task
        return out

    def _side_question(self, question: str) -> dict:
        """/btw: answered beside the chat, never written into it. One at a time —
        a new question, or /btw stop, ends the one before."""
        before = getattr(self, "_side_cancel", None)
        if before is not None:
            before.set()
        mine = self._side_cancel = threading.Event()
        if question.lower() != "stop":
            def work():
                from ..side_question import answer
                said = {"question": question}
                try:
                    said["answer"] = answer(self.loop, self.session, question, mine)
                except Exception as e:  # noqa: BLE001 - shown on the card
                    said["error"] = str(e)[:300]
                if not mine.is_set():
                    self.bus.publish(self.chat_id, "side_answer", said)
            threading.Thread(target=work, daemon=True, name="aura-btw").start()
        return {"lines": [], "task": None, "exit": False}

    def _ctx_ask(self, prompt: str) -> str:
        import re
        yes_no = re.search(r"\s*\[y/n\]\s*$", prompt, re.I)
        if yes_no:                       # Buttons; closing the card is a "no", never a "yes"
            ans = self.requests.ask(self.chat_id, "question",
                                    {"question": prompt[:yes_no.start()], "options": ["Yes", "No"],
                                     "multi": False, "free": False}, default="No")
            return "y" if str(ans).strip().lower() in ("y", "yes") else "n"    # Typed or picked
        ans = self.requests.ask(self.chat_id, "question",
                                {"question": prompt, "options": [],
                                 "multi": False, "free": True}, default="")
        return str(ans)

    def _ctx_choose(self, title: str, options: list):
        labels = [str(o[0]) for o in options]
        ans = self.requests.ask(self.chat_id, "question",
                                {"question": title, "options": labels,
                                 "multi": False, "free": False,
                                 "current": next((str(o[0]) for o in options
                                                  if len(o) > 3 and o[3]), "")}, default="")
        for o in options:
            if str(o[0]) == str(ans):
                return o[1]
        return None

    def _show_context(self) -> None:
        gov = getattr(self.loop, "governor", None)
        if gov is None:
            print("context isn't tracked here")
            return
        msgs = self.session.messages
        n = gov.count(msgs)
        total = gov.ctx or 1
        used = self.ctx_used or n
        print(f"context  {used:,} of {total:,} tokens ({100 * used // total}%)")
        buckets = {"instructions": 0, "notes added each step": 0,
                   "conversation": 0, "tool results": 0}
        for i, msg in enumerate(msgs):
            t = gov.est_tokens_msg(msg)
            if msg["role"] == "system":
                buckets["instructions" if i == 0 else "notes added each step"] += t
            elif msg["role"] == "tool":
                buckets["tool results"] += t
            else:
                buckets["conversation"] += t
        for k, v in buckets.items():
            print(f"  {k:24s} {v:8d} tok  {100 * v // max(1, n)}% of the saved chat")
        try:
            from ..ctx_probe import describe_source
            print("  window: " + describe_source(getattr(self.loop, "ctx_source", None)))
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------- shell ---
    def run_shell(self, cmd: str, run_id: str | None = None) -> dict:
        """!cmd — the user's own command through the same safety checks (m.execute),
        the output lands in the chat so Aura sees it (the terminal's rule)."""
        if self._running:
            self.bus.publish(self.chat_id, "notice",
                             {"level": "warn",
                              "text": "wait for the task to end, or stop it"})
            return {"ok": False, "reason": "running"}
        started = {"cmd": cmd}
        if run_id is not None:
            started["run_id"] = run_id
        self.bus.publish(self.chat_id, "shell_started", started)
        t0 = time.monotonic()

        def work():
            raw, err = "", None
            try:
                fn = self.m._fs["run_command"]
                self.m._by_user = True          # The user's own command: no outside card
                try:
                    raw = str(self.m.execute("run_command", {"cmd": cmd}, fn))
                finally:
                    self.m._by_user = False
            except Exception as e:  # noqa: BLE001
                err = str(e)
            ms = int((time.monotonic() - t0) * 1000)
            import re as _re
            import json as _json
            code = None
            try:
                execution = _json.loads(raw)
                if isinstance(execution, dict):
                    candidate = execution.get("exit_code")
                    if type(candidate) is int:
                        code = candidate
            except (ValueError, TypeError):
                pass
            if code is None:
                mcode = _re.search(r"exit code (\d+)", raw)
                if mcode:
                    code = int(mcode.group(1))
            from ..tui.cells import command_output      # The terminal's own reading
            _code, _out, _err = command_output(raw)
            code = _code if code is None else code
            body = (_out + ("\n" + _err if _err else "")).strip()
            note = (f"I ran this command myself: `{cmd}`"
                    + (f" (exit {code})" if code is not None else "")
                    + (f"\n```\n{body[-4000:]}\n```" if body else "\n(no output)")
                    if not err else f"I tried to run `{cmd}` myself: {err}")
            try:
                self.session.append("user", content=note)
            except Exception:  # noqa: BLE001
                pass
            done = {"cmd": cmd, "code": code, "out": raw, "text": body, "err": err,
                    "duration_ms": ms}
            if run_id is not None:
                done["run_id"] = run_id
            self.bus.publish(self.chat_id, "shell_done", done)
        threading.Thread(target=work, daemon=True,
                         name=f"aura-sh-{self.chat_id}").start()
        return {"ok": True}

    # ---------------------------------------------------------- settings --
    def _restore_panel_tool_groups(self, saved: dict) -> None:
        """Reapply this chat's three native /tools choices after cold open."""
        tool_list = getattr(self.loop, "tool_list", None)
        choices = (saved or {}).get("tool_groups") or {}
        if tool_list is None or not isinstance(choices, dict):
            return
        from ..toolsets import tools_command
        for key, group in (("web", "web"), ("helper", "helpers"),
                           ("findaway", "find")):
            for value, names in (choices.get(key) or {}).items() if isinstance(
                    choices.get(key), dict) else ():
                if value not in ("on", "off", "auto") or names is not True:
                    continue
                tools_command(tool_list, [value, group])

    def _remember_panel_tool_groups(self, previous: dict | None = None) -> None:
        """Keep native per-chat tool states inside the existing session record."""
        tool_list = getattr(self.loop, "tool_list", None)
        if tool_list is None:
            return
        payload = dict(self.session.settings or {})
        old = (previous or payload).get("tool_groups")
        mapping = {
            "web": ("web", tool_list),
            "helper": ("helpers", tool_list),
            "findaway": ("find", tool_list),
        }
        choices = {}
        for key, (group, owner) in mapping.items():
            on, off, auto = (group in owner.chat_on, group in owner.chat_off,
                             group in owner.chat_auto)
            prior = (old or {}).get(key) if isinstance(old, dict) else None
            if on or off or auto or isinstance(prior, dict):
                choices[key] = {"on": on, "off": off, **({"auto": True} if auto else {})}
        if choices or old:
            payload["tool_groups"] = choices
            self.session.record_settings(payload)

    def context_numbers(self) -> dict:
        """How full the model's window is, counted as the terminal's bar counts it."""
        gov = getattr(self.loop, "governor", None)
        if not (gov and gov.ctx):
            return {"used": 0, "total": 0}
        used = self.ctx_used or 0
        if not used:
            try:
                used = gov.count(self.session.messages)
            except Exception:  # noqa: BLE001
                used = 0
        return {"used": used, "total": gov.ctx}

    def settings(self) -> dict:
        from .. import session_settings as _sset
        from ..options import get as _oget
        out = _sset.capture(self.loop, self.state, self._feature_set)
        out["research"] = getattr(self.loop, "research_mode", None) or _oget("research.mode")
        out["think"] = out.get("thinking") or "auto"        # The name it is set by
        out["proof"] = "on" if "proof" in out["features"] else "off"
        from ..sandbox import here as _box_here
        here = _box_here()                    # Is there a sandbox on this computer at all?
        out["sandbox"] = "on" if getattr(self.m, "sandbox_on", False) else "auto" if here else "none"
        out["sandbox_here"] = here
        tool_list = getattr(self.loop, "tool_list", None)
        if tool_list is not None:
            out.update(tool_switches(tool_list.chat_on, tool_list.chat_off, tool_list.chat_auto))
        try:
            out["title"] = getattr(self.session, "title", "")
            out["id"] = self.chat_id
        except Exception:  # noqa: BLE001
            pass
        return out

    def set(self, values: dict, permanent: bool = False) -> dict:
        from ..features import for_chat
        with for_chat(self.switches):
            return self._set(values, permanent)

    def _set(self, values: dict, permanent: bool = False) -> dict:
        changing_model = any(k in values for k in ("model", "provider"))
        if not changing_model:
            return self._set_settings(values, permanent=permanent)
        from ..profile_store import get_profile
        for key in ("model", "provider"):
            if key not in values:
                continue
            name = str(values[key])
            cfg = get_profile(name)
            if cfg is None:
                return {"ok": False, "reason": "unknown_profile",
                        "error": f"no model setup named {name} — add it first"}
            if not (values.get("model_name") or cfg.get("model")):
                return {"ok": False, "reason": "no_model",
                        "error": f"no model is chosen for {name} yet — pick one from the list"}
        # Keep model selection and the start-of-turn transition under one lock:
        # no new turn can start on a partially applied model switch.
        with self._lock:
            if self._running:
                return {"ok": False, "reason": "running",
                        "error": "wait for this turn to finish before switching models"}
            return self._set_settings(values, permanent=permanent)

    def _set_settings(self, values: dict, permanent: bool = False) -> dict:
        from .. import features
        from ..options import by_key as _option, set_ as _oset, tokens_in as _tokens_in
        from ..config import PRESET_TABLE, SETTINGS_KEYS
        from ..session_settings import BUDGET_KEYS

        # Validate the complete request before touching a live loop, process
        # feature state or profile defaults. Desktop must never acknowledge an
        # ignored key (or an earlier partial update) as a successful change.
        supported = {"model", "model_name", "provider", "mode", "assist", "think", "features",
                     "preset", "proof", "helper", "web", "findaway", "sandbox", "research",
                     "context_length", "budget", "debug_raw"}
        for key, value in values.items():
            error = None
            if key not in supported:
                error = "unsupported setting"
            elif key in ("helper", "web", "sandbox") and value not in ("on", "off", "auto"):
                error = "expected on, off or auto"
            elif key in ("proof", "findaway") and value not in ("on", "off"):
                error = "expected on or off"
            elif key in ("helper", "web", "findaway") and getattr(self.loop, "tool_list", None) is None:
                error = "this runtime has no native tool-group owner"
            elif key == "mode" and value not in ("act", "plan", "discuss"):
                error = "expected act, plan or discuss"
            elif permanent and key == "mode" and value not in _option("assist.start").choices:
                error = "no supported permanent assist.start default for this mode"
            elif key == "assist" and value not in ("L1", "L2", "L3"):
                error = "expected L1, L2 or L3"
            elif key == "think" and value not in _option("model.thinking").choices:
                error = "expected auto, off, low, medium or high"
            elif key == "research" and value not in ("basic", "normal", "deep"):
                error = "expected basic, normal or deep"
            elif key == "context_length" and _tokens_in(value) is None:
                error = "expected a native context size such as 256k or 262144"
            elif key == "preset" and (
                    not isinstance(value, str) or value not in features.PRESETS):
                error = "unknown native feature preset"
            elif key == "features" and (
                    not isinstance(value, (list, tuple, set, frozenset))
                    or any(not isinstance(name, str) or name not in features.FEATURES
                           for name in value)):
                error = "expected an array of native feature names"
            elif key == "budget":
                if isinstance(value, str):
                    if value not in PRESET_TABLE:
                        error = "unknown native budget preset"
                elif not isinstance(value, dict):
                    error = "expected a native preset name or a budget dictionary"
                elif any(field not in BUDGET_KEYS for field in value):
                    error = "unsupported budget field"
                elif "preset" in value and (
                        not isinstance(value["preset"], str)
                        or value["preset"] not in PRESET_TABLE):
                    error = "unknown native budget preset"
                else:
                    for field, raw in value.items():
                        if field == "preset":
                            continue
                        if field in ("prune_pct", "compact_pct"):
                            if type(raw) not in (int, float) or not 0 <= raw <= 1:
                                error = f"{field} must be a number from 0 through 1"
                        elif field == "tool_output" and (type(raw) is not int or raw < 0):
                            error = "tool_output must be a non-negative integer"
                        elif raw is not None and (type(raw) is not int or raw < 0):
                            error = f"{field} must be a non-negative integer or null"
                        if error:
                            break
            elif key == "debug_raw" and permanent:
                error = "debug_raw has no supported permanent profile default"
            elif key == "debug_raw" and type(value) is not bool:
                error = "expected a boolean"
            if error:
                return {"ok": False, "reason": "invalid_setting",
                        "error": f"{key}: {error}", "key": key}

        applied = []
        authorization = {}
        p = self.loop.llm.p
        for k, v in values.items():
            if k == "model" or k == "provider":
                from .. import session_settings as _sset
                note = _sset.switch_provider(self.loop, str(v), self.eng,
                                             values.get("model_name"))
                self.profile = p = self.loop.llm.p
                applied.append(k)
                if note:
                    self.bus.publish(self.chat_id, "notice", {"level": "info", "text": note})
            elif k == "mode" and v in ("act", "plan", "discuss"):
                self.m.mode = v
                authorization["mode"] = v
                applied.append(k)
                if permanent:
                    _oset("assist.start", v)
            elif k == "assist" and v in ("L1", "L2", "L3"):
                self.m.assist = v
                authorization["assist"] = v
                applied.append(k)
                if permanent:
                    _oset("assist.level", v)
            elif k == "think":
                p.thinking = v
                applied.append(k)
                if permanent:
                    _oset("model.thinking", v)
            elif k == "features":
                if permanent:
                    # An array is the native exact per-session set.
                    features.apply_preset("off", permanent=True)
                    for name in sorted(set(v)):
                        features.set_feature(name, True, permanent=True)
                self._feature_set = set(v)
                applied.append(k)
            elif k == "preset" and v in features.PRESETS:
                features.apply_preset(v, permanent=permanent)
                self._feature_set = set(features.PRESETS[v])
                applied.append(k)
            elif k == "proof":
                selected = set(self._feature_set) if self._feature_set is not None else features.active()
                (selected.add if v == "on" else selected.discard)("proof")
                features.set_feature("proof", v == "on", permanent=permanent)
                self._feature_set = selected
                applied.append(k)
            elif k in ("helper", "web", "findaway"):
                from ..toolsets import tools_command
                group = {"helper": "helpers", "web": "web", "findaway": "find"}[k]
                tools_command(self.loop.tool_list,
                              [v, group] + (["permanent"] if permanent else []))
                if permanent and k == "web" and v != "auto":
                    _oset("web.open_sources", v)
                elif permanent and k == "findaway":
                    _oset("assist.find_a_way", v)
                applied.append(k)
            elif k == "sandbox":
                # The CLI owns the per-chat box preference and its durable
                # chat-state record; permanent also updates the global option.
                self.run_command(f"/sandbox {v}")
                if permanent:
                    _oset("sandbox.required", "on" if v == "on" else "off")
                applied.append(k)
            elif k == "research" and v in ("basic", "normal", "deep"):
                self.loop.research_mode = v
                applied.append(k)
                if permanent:
                    _oset("research.mode", v)
            elif k == "context_length":
                size = _tokens_in(v)
                assert size is not None        # Established by complete prevalidation.
                from ..session_settings import apply_context_override
                apply_context_override(self.loop, size)
                applied.append(k)
                if permanent:
                    from ..profile_store import set_profile
                    set_profile(getattr(p, "name", "active"), activate=False,
                                context_length=size)
            elif k == "budget":
                from ..config import (load_saved_settings, resolve_settings,
                                      save_saved_settings)
                native = v if isinstance(v, str) else v.get("preset")
                if native:
                    self.loop.settings = resolve_settings(native)
                s = getattr(self.loop, "settings", None)
                if s is None:
                    return {"ok": False, "reason": "invalid_setting",
                            "error": "budget: this runtime has no native settings owner",
                            "key": k}
                if isinstance(v, dict):
                    for bk in SETTINGS_KEYS:
                        if bk in v:
                            setattr(s, bk, v[bk])
                from .. import session_settings as _sset
                current = _sset.capture(
                    self.loop, self.state, self._feature_set)["budget"]
                _sset.apply(self.loop, {"budget": current}, self.eng, self.state)
                if permanent:
                    saved = load_saved_settings()
                    if native:
                        # A preset is a replacement budget snapshot, not a new
                        # layer over unrelated historical per-key overrides.
                        # Keep non-budget options, then save exactly this
                        # request's explicit fields (including explicit nulls).
                        for bk in SETTINGS_KEYS:
                            saved.pop(bk, None)
                        saved["preset"] = native
                    if isinstance(v, dict):
                        for bk in SETTINGS_KEYS:
                            if bk in v:
                                saved[bk] = v[bk]
                    save_saved_settings(saved)
                applied.append(k)
            elif k == "debug_raw":
                self.state["debug_raw"] = bool(v)
                applied.append(k)
        from .. import session_settings as _sset
        if authorization:
            self.m.remember_chat_state(authorization)
        _sset.remember(self.loop, self.session, self.state, self._feature_set)
        self._remember_panel_tool_groups()
        if permanent:
            names = {"preset": "features", "think": "thinking"}
            canonical = tuple(names.get(key, key) for key in applied)
            self.runtimes.defaults_take(*canonical)
            # defaults_take's legacy first-open lookup is not necessarily the
            # caller. Pin each value to this actual runtime's native capture so
            # a second chat never publishes the first chat's budget/settings.
            defaults = getattr(self.runtimes, "_defaults", None)
            if isinstance(defaults, dict):
                current = self.settings()
                for key in canonical:
                    if key in current:
                        defaults[key] = current[key]
        self.bus.publish(self.chat_id, "chat_meta", {"settings": self.settings()})
        return {"ok": True, "applied": applied}

    # -------------------------------------------------------------- misc ---
    def close(self) -> None:
        """Closing the chat: waiting requests get default answers (frees the
        engine thread), a running turn is asked to stop."""
        with self._lifecycle_lock:
            self._closed = True
            look = self._look
            if look is not None:
                look["stop"].set()
            threads = ({self._thread, look and look["thread"]}
                       | set(getattr(self, "_retiring_threads", set())))
        self.requests.close_chat(self.chat_id)
        if self._running:
            self.stop()
        for thread in threads:
            if (thread is not None and thread is not threading.current_thread()
                    and thread.is_alive()):
                # Registry callers must not admit a replacement while any old
                # worker, including a handed-off predecessor, is still finishing.
                # Completed or never-started threads must not mask a start error
                # with a different join-before-start exception.
                thread.join()
