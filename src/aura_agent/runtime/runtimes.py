"""The chats open now: one running turn each, per-chat settings kept apart, shared defaults
for what a permanent setting becomes. One process-wide cron watcher and kill watch.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from . import chat_marks
from .bus import Bus
from .chat import ChatRuntime
from .requests import Requests


class _PendingOpen:
    """One in-progress construction shared by callers for the same chat."""

    def __init__(self):
        self.done = threading.Event()
        self.disposed = threading.Event()
        self.cancel_requested = False
        self.runtime = None
        self.error = None


class Runtimes:
    def __init__(self, eng, profile_name: str | None = None):
        self.eng = Path(eng)
        self.profile_name = profile_name
        self.bus = Bus()
        self.requests = Requests(self.bus)
        self.requests.on_wait = lambda chat, waiting: (
            chat_marks.put if waiting else chat_marks.drop)(self.eng, chat, "asks")
        self.by_id: dict[str, ChatRuntime] = {}
        self._registry = threading.RLock()
        self._opening: dict[str, _PendingOpen] = {}
        self._closing: dict[str, threading.Event] = {}
        self.leaving: set[str] = set()       # Being deleted: takes no more messages
        self._defaults: dict | None = None
        self._cron_t = 0.0
        self._cron_seen: dict | None = None
        self._stop = threading.Event()
        try:
            from .. import __version__ as _v
            self.version = _v
        except Exception:  # noqa: BLE001
            self.version = "?"
        threading.Thread(target=self._kill_watch, daemon=True,
                         name="aura-killwatch").start()
        threading.Thread(target=self._cron_watch, daemon=True,
                         name="aura-cronwatch").start()

    def open(self, ref: str | None = None, task: str | None = None,
             fork: tuple[str, int] | None = None, *,
             model_profile: str | None = None) -> ChatRuntime:
        """Open (or reuse) a chat without constructing competing executors."""
        if fork is not None:
            src = self.get(fork[0])
            if src is None:
                src = self.open(fork[0])
            branch = src.session.fork(fork[1], label=f"fork-{src.chat_id}")
            return self._store_new(ChatRuntime(self, _session=branch,
                                               _model_profile=model_profile))
        if ref is not None:
            existing = self.get(ref)
            if existing is not None:
                return existing
            from .. import session_store
            from ..sessions import Session
            path, _ = session_store.resolve(self.eng, ref, everywhere=False)
            if path is None:
                raise LookupError(f"no such chat in this project: {ref}")
            session = Session(path)
            there = Path(session.path).exists()
            session.ensure_meta()

            def build():
                if there and not Path(session.path).exists():    # Deleted while this call waited
                    raise LookupError(f"no such chat in this project: {ref}")
                return ChatRuntime(self, _session=session, _model_profile=model_profile)
            # Claim after resolving the canonical ID, but before AgentLoop setup.
            return self._single_open(session.id, build)
        # A fresh lazy chat has no pre-existing identity to synchronize on.
        return self._store_new(ChatRuntime(self, task=task,
                                           _model_profile=model_profile))

    def _require_local_session(self, session):
        from ..session_store import notebook_of
        home = notebook_of(Path(session.path)).resolve()
        if home != self.eng.resolve() and home.parent != self.eng.resolve() / "delegates":
            raise LookupError(f"chat belongs to another project: {session.id}")
        return session

    def _await_closed(self, chat_id: str) -> None:
        with self._registry:
            closing = self._closing.get(chat_id)
        if closing is not None:
            closing.wait()

    def _store_new(self, runtime):
        """Publish a new identity without competing with an in-flight open."""
        cid = runtime.chat_id
        try:
            self._require_local_session(runtime.session)
        except BaseException:
            # The caller already constructed an executor; validation failure
            # must not leave its provider/tool/background threads running.
            runtime.close()
            raise
        duplicate = None
        while True:
            self._await_closed(cid)
            with self._registry:
                if self._stop.is_set():
                    break
                existing = self.get(cid)
                if existing is not None:
                    if existing is runtime:
                        return runtime
                    duplicate, runtime = runtime, existing
                    break
                pending = self._opening.get(cid)
                if pending is None:
                    self.by_id[cid] = runtime
                    return runtime
            # Never hold the registry lock across construction or cancellation.
            pending.disposed.wait()
            failure = pending.error
            if failure is not None:
                try:
                    runtime.close()
                except BaseException as cleanup_error:
                    # The earlier pending outcome has priority. Preserve a
                    # duplicate's cleanup failure as its cause instead of
                    # changing one shared construction failure per caller.
                    raise failure from cleanup_error
                raise failure
        if duplicate is None:
            runtime.close()
            raise RuntimeError("runtime registry is stopped")
        duplicate.close()
        return runtime

    def _single_open(self, cid: str, factory):
        """Execute one constructor per canonical ID and share its outcome.

        The registry lock is released while constructing a model/mediator or
        waiting for authorization. A per-chat event shares success/failure.
        """
        while True:
            self._await_closed(cid)
            with self._registry:
                if self._stop.is_set():
                    raise RuntimeError("runtime registry is stopped")
                if cid in self.leaving:
                    raise LookupError(f"no such chat in this project: {cid}")
                existing = self.get(cid)
                if existing is not None:
                    return existing
                pending = self._opening.get(cid)
                if pending is None:
                    pending = _PendingOpen()
                    self._opening[cid] = pending
                    break
            pending.done.wait()
            if pending.error is not None:
                raise pending.error
            if pending.runtime is not None:
                return pending.runtime
        cancelled_runtime = None
        try:
            runtime = factory()
            if runtime.chat_id != cid:
                runtime.close()
                raise RuntimeError(
                    f"chat identity changed while opening {cid}: {runtime.chat_id}")
            pending.runtime = runtime
        except BaseException as error:
            pending.error = error
            raise
        finally:
            with self._registry:
                if (pending.runtime is not None
                        and (pending.cancel_requested or self._stop.is_set())):
                    cancelled_runtime = pending.runtime
                    pending.runtime = None
                    if pending.error is None:
                        pending.error = RuntimeError("chat opening cancelled")
                if pending.runtime is not None:
                    self.by_id[cid] = pending.runtime
                if cancelled_runtime is None:
                    self._opening.pop(cid, None)
                    pending.done.set()
                    pending.disposed.set()
        if cancelled_runtime is not None:
            try:
                cancelled_runtime.close()
            except BaseException as error:
                pending.error = error
                raise
            finally:
                # A late lifecycle caller must find this record until the
                # rejected constructor has actually finished closing.
                with self._registry:
                    if self._opening.get(cid) is pending:
                        self._opening.pop(cid)
                    pending.done.set()
                    pending.disposed.set()
            assert pending.error is not None
            raise pending.error
        return runtime

    def register(self, session, *, defer_authorization: bool = False,
                 model_profile: str | None = None):
        """Register the actual selected session, including a lazy one in memory."""
        self._require_local_session(session)
        return self._single_open(
            session.id,
            lambda: ChatRuntime(self, _session=session, _defer_features=True,
                                _defer_grants=defer_authorization,
                                _model_profile=model_profile))

    def reopen(self, session) -> ChatRuntime:
        """The same chat again, right after close(): it only changed folders, so
        the permissions it had a moment ago stay without a new question."""
        return self._single_open(
            session.id, lambda: ChatRuntime(self, _session=session, _same_sitting=True))

    def get(self, chat_id: str) -> ChatRuntime | None:
        with self._registry:
            rt = self.by_id.get(chat_id)
        if rt is None:
            return None
        try:
            self._require_local_session(rt.session)
        except LookupError:
            return None
        return rt

    def close(self, chat_id: str) -> None:
        while True:
            earlier_close = None
            with self._registry:
                earlier_close = self._closing.get(chat_id)
                if earlier_close is None:
                    rt = self.get(chat_id)
                    if rt is not None and self.by_id.get(chat_id) is rt:
                        self.by_id.pop(chat_id)
                        self._closing[chat_id] = threading.Event()
                        break
                    rt = None
                    pending = self._opening.get(chat_id)
                    if pending is None:
                        return
                    pending.cancel_requested = True
                    # Resolve a constructor parked in its initial authorization
                    # request before waiting for its single-flight completion.
                    self.requests.close_chat(chat_id)
            if earlier_close is not None:
                earlier_close.wait()
                continue
            pending.disposed.wait()
        # Stop provider/tools outside the registry lock so other chats continue.
        # Admission of a replacement waits for both rt.close() and its turn.
        try:
            rt.close()
        finally:
            with self._registry:
                closed = self._closing.pop(chat_id, None)
                if closed is not None:
                    closed.set()

    def defaults_take(self, *keys: str) -> None:
        """A `permanent` change also becomes the default for chats opened later
        (this process, like the terminal's in-memory profile defaults)."""
        if "model" in keys:                  # Read back what was saved, not some open chat
            from ..profile_store import active_name
            self.default_model(active_name())
            keys = tuple(k for k in keys if k not in ("provider", "model", "base_url"))
        if self._defaults is None or not self.by_id:
            return
        some = next(iter(self.by_id.values()))
        from .. import session_settings as _sset
        now = _sset.capture(some.loop, some.state)
        for k in keys:
            if k in now:
                self._defaults[k] = now[k]

    def default_model(self, setup: str) -> None:
        """New chats start with this model setup from now on."""
        from ..config import resolve
        p = resolve(setup)
        if self.profile_name:                # Aura was opened with another one
            self.profile_name = setup
        if self._defaults is not None:
            self._defaults.update(provider=p.name, model=p.model, base_url=p.base_url)
            self._defaults.pop("context_length", None)
            if p.context_length:
                self._defaults["context_length"] = p.context_length

    # -------------------------------------------------------- watches -----
    def _kill_watch(self) -> None:
        flag = self.eng / ".kill"
        while not self._stop.is_set():
            try:
                if flag.exists():
                    for rt in list(self.by_id.values()):
                        rt.state["killed"] = True
            except Exception:  # noqa: BLE001
                pass
            self._stop.wait(0.5)

    def _cron_watch(self) -> None:
        from ..cronops import load_jobs
        while not self._stop.wait(30):
            try:
                seen, cur = self._cron_seen, {
                    j.get("id"): (j.get("last_run_ts"), j.get("last_status"),
                                  j.get("last_note"))
                    for j in load_jobs(self.eng)}
                self._cron_seen = cur
                if seen is None:
                    continue
                for jid, (ts, st, note) in cur.items():
                    if ts and seen.get(jid, (None,))[0] != ts \
                            and note != "run from the chat":
                        self.bus.publish(None, "cron", {"job": jid, "status": st or "?",
                                                        "note": note or ""})
            except Exception:  # noqa: BLE001 - a broken jobs file never stops the app
                continue

    def shutdown(self) -> None:
        with self._registry:
            self._stop.set()
            pending_ids = list(self._opening)
            for chat_id in pending_ids:
                self._opening[chat_id].cancel_requested = True
            for chat_id in pending_ids:
                self.requests.close_chat(chat_id)
        # Close already-open chats only after in-progress constructors have
        # published or failed, so no new executor escapes core shutdown.
        while True:
            with self._registry:
                pending = next(iter(self._opening.values()), None)
            if pending is None:
                break
            pending.disposed.wait()
        with self._registry:
            ids = list(self.by_id)
        for cid in ids:
            self.close(cid)
