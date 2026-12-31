"""Thin CLI session selector over the canonical per-chat runtime registry."""
from __future__ import annotations

from pathlib import Path

from ..sessions import Session, new_session


def _active_reference(runtimes, ref: str):
    if not ref:
        return None
    import re
    key = ref.lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{3,12}", key):
        return None
    current = runtimes.get(key)
    if current is not None:
        return current
    with runtimes._registry:
        candidates = [runtime for chat_id, runtime in runtimes.by_id.items()
                      if chat_id.lower().startswith(key.lower())]
    if len(candidates) > 1:
        raise LookupError(f"{len(candidates)} live chats match {ref!r}; give more of the id")
    return candidates[0] if candidates else None


def _session_used_ts(session) -> float:
    """The same last-record timestamp used by session_store.list_sessions."""
    timestamps = []
    for record in session._records():
        try:
            timestamps.append(float(record.get("ts") or 0))
        except (TypeError, ValueError):
            pass
    if timestamps:
        return max(timestamps)
    try:
        return float((session.meta or {}).get("created") or 0)
    except (TypeError, ValueError):
        return 0.0


def _latest_source(runtimes, ref: str | None):
    """Resolve an explicit reference, or latest by use including lazy chats."""
    if ref:
        return _active_reference(runtimes, ref) or runtimes.open(ref)
    from ..session_store import list_sessions
    disk = next((row for row in list_sessions(runtimes.eng)
                 if not row.get("archived")), None)
    disk_used = float(disk.get("used_ts") or 0) if disk else -1.0
    latest = None
    latest_used = disk_used
    with runtimes._registry:
        live = list(runtimes.by_id.values())
    for runtime in live:
        if (runtime.session.flags or {}).get("archived"):
            continue
        used = _session_used_ts(runtime.session)
        if used > latest_used:
            latest, latest_used = runtime, used
    if latest is not None:
        return latest
    if disk is not None:
        return runtimes.open("latest")
    raise LookupError("fork: no source session")


def open_cli_session(runtimes, *, name: str | None = None,
                     session_file: str | None = None, fork: str | None = None,
                     task: str | None = None, model_profile: str | None = None):
    """Select a CLI chat in the one registry that also owns Desktop chats."""
    if model_profile is not None:
        from ..profile_store import get_profile
        if get_profile(model_profile) is None:
            raise LookupError(f"no model setup '{model_profile}'")
    if fork:
        # Latest means last used, not whichever runtime happened to open last.
        try:
            source_runtime = _latest_source(runtimes, session_file)
        except LookupError:
            if session_file:
                raise
            source = new_session(runtimes.eng / "sessions", fork)
            return _register(runtimes, source, model_profile)
        return runtimes.open(
            fork=(source_runtime.chat_id, source_runtime.session.seq),
            model_profile=model_profile)
    if session_file:
        current = _active_reference(runtimes, session_file)
        if current is not None:
            from ..config import resolve
            if model_profile is not None:
                resolve(model_profile)
            return current
        raw_path = Path(session_file)
        if raw_path.suffix == ".jsonl" and raw_path.exists():
            return _register(runtimes, Session(raw_path), model_profile)
        return runtimes.open(session_file, model_profile=model_profile)
    if not name:
        return runtimes.open(task=task or "chat", model_profile=model_profile)
    named = Session(runtimes.eng / "sessions" / f"{name}.jsonl")
    if not named.path.exists():
        named.path.touch()
    return _register(runtimes, named, model_profile)


def _register(runtimes, session: Session, model_profile: str | None):
    session.ensure_meta()
    current = runtimes.get(session.id)
    if current is not None:
        if model_profile is not None:
            from ..config import resolve
            resolve(model_profile)
        return current
    return runtimes.register(session, model_profile=model_profile)
