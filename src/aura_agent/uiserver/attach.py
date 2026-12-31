"""Profile-scoped credentials for a CLI attaching to its running Desktop core."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import math

from .. import keystore, paths, save_file


class AttachError(RuntimeError):
    """The running core cannot publish or recover a safe attach credential."""


@dataclass(frozen=True)
class AttachCredential:
    profile: str
    url: str
    pid: int
    started: float
    token: str = field(repr=False)

    def headers(self) -> dict[str, str]:
        """A fresh header dictionary; never include the token in a URL."""
        return {"Authorization": f"Bearer {self.token}", "X-Aura-App": "1"}


def _identity(lock: dict) -> tuple[int, int, float]:
    try:
        port, pid, started = lock["port"], lock["pid"], lock["started"]
    except (KeyError, TypeError) as error:
        raise AttachError("invalid Desktop lock identity") from error
    if (type(port) is not int or not 0 < port < 65536
            or type(pid) is not int or pid <= 0
            or isinstance(started, bool) or not isinstance(started, (int, float))
            or not math.isfinite(started)):
        raise AttachError("invalid Desktop lock identity")
    return port, pid, float(started)


def _profile(profile_name: str | None) -> str:
    active = paths.profile_name()
    if profile_name is not None and profile_name != active:
        raise AttachError("app profile does not match the active profile keystore")
    return active


def _credential(profile_name: str | None, lock: dict, token: str) -> AttachCredential:
    profile = _profile(profile_name)
    port, pid, started = _identity(lock)
    if not isinstance(token, str) or not token:
        raise AttachError("empty Desktop attach credential")
    return AttachCredential(profile=profile, url=f"http://127.0.0.1:{port}",
                            pid=pid, started=started, token=token)


PREFIX = "desktop-attach/"


def is_internal(name: str) -> bool:
    """The app's own per-run attach secrets — not keys the person made."""
    return isinstance(name, str) and name.startswith(PREFIX)


# With the keys behind a password, this run's own secret can't be: the app has
# to start before anyone can type the password.
_FILE = "desktop-attach.json"


def _own() -> dict:
    try:
        return dict(json.loads(save_file.read_text(paths.profile_dir() / _FILE)))
    except (OSError, ValueError, TypeError):
        return {}


def _own_write(entries: dict) -> None:
    path = paths.profile_dir() / _FILE
    if not entries:
        path.unlink(missing_ok=True)
        return
    save_file.write_text(path, json.dumps(entries))
    keystore._owner_only(path)


def _put(name: str, token: str) -> bool:
    if keystore.backend() != "vault":
        return keystore.put(name, token)
    _own_write({**_own(), name: token})
    return _own().get(name) == token


def _get(name: str) -> str | None:
    return _own().get(name) or keystore.get(name)


def _names() -> list[str]:
    return [n for n in {*_own(), *keystore.names()} if is_internal(n)]


def _remove(name: str) -> None:
    own = _own()
    if own.pop(name, None) is not None:
        _own_write(own)
    if name in keystore.names():
        keystore.remove(name)


def leave_vault() -> None:
    """After the keys were locked: take a running app's own secret back out."""
    for name in [n for n in keystore.names() if is_internal(n)]:
        token = keystore.get(name)
        if token and _put(name, token):
            keystore.remove(name)


def sweep_stale(keep: str | None = None) -> int:
    """A clean quit revokes its own secret; a crash, a forced close or a shutdown
    cannot, so each start clears what dead runs left behind.
    """
    from ..running import alive
    removed = 0
    for name in _names():
        if name == keep:
            continue
        try:
            pid = int(name[len(PREFIX):].split("/", 1)[0])
        except ValueError:
            pid = 0
        if pid > 0 and alive(pid):
            continue
        try:
            _remove(name)
            removed += 1
        except Exception:  # noqa: BLE001 - a stale name must never block the start
            pass
    return removed


def credential_key(lock: dict) -> str:
    """The public, generation-specific key name; the secret value is separate."""
    port, pid, started = _identity(lock)
    return f"desktop-attach/{pid}/{port}/{started:.1f}"


def publish_credential(profile_name: str | None, lock: dict,
                       token: str) -> AttachCredential:
    """Publish only after validating the active profile and reading the store back."""
    credential = _credential(profile_name, lock, token)
    try:
        sweep_stale(keep=credential_key(lock))
    except Exception:  # noqa: BLE001 - cleanup is best effort
        pass
    try:
        published = _put(credential_key(lock), token)
    except Exception as error:  # backend/lock failures are not safe to ignore
        raise AttachError(
            "could not store the Desktop attach credential in the active profile keystore"
        ) from error
    if not published:
        raise AttachError(
            "could not store the Desktop attach credential in the active profile keystore"
        )
    return credential


def read_credential(profile_name: str | None = None, eng=None) -> AttachCredential | None:
    """Recover a credential for a live same-profile core, never another profile."""
    active = paths.profile_name()
    if profile_name is not None and profile_name != active:
        return None
    from .launch import probe_lock
    lock = probe_lock(profile_name, eng)
    if lock is None:
        return None
    token = _get(credential_key(lock))
    if not token:
        return None
    return _credential(profile_name, lock, token)


def revoke_credential(profile_name: str | None, lock: dict | None) -> None:
    """Revoke this server generation, including a dead server during cleanup."""
    if lock is None:
        return
    _profile(profile_name)
    name = credential_key(lock)
    try:
        _remove(name)
        revoked = name not in _names()
    except Exception as error:
        raise AttachError("could not revoke the Desktop attach credential") from error
    if not revoked:
        raise AttachError("could not revoke the Desktop attach credential")
