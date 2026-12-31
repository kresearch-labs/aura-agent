"""Discover the shared local Aura backend, starting the public app launcher if needed.

The spawned backend owns the engines and profiles. Closing a CLI view does not
terminate that backend; only the process that created it may explicitly stop it.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

from .. import paths
from ..uiserver.attach import AttachError
from .remote import RemoteCore

_GUARD_NAME = "app.core-startup.json"
_MUTEX_NAME = "app.core-startup.mutex"


def _pid_alive(pid: int) -> bool:
    if type(pid) is not int or pid <= 0:
        return False
    # Never os.kill(pid, 0) here: on Windows signal 0 is CTRL_C_EVENT, which
    # interrupts the other process instead of probing it. running.alive uses
    # OpenProcess/GetExitCodeProcess on Windows and the signal-0 probe elsewhere.
    from ..running import alive
    return alive(pid)


def _same_open_file(fd: int, path: Path) -> bool:
    """Whether *path* still names the exact file opened as *fd*."""
    try:
        opened, current = os.fstat(fd), os.stat(path)
    except OSError:
        return False
    return ((opened.st_dev, opened.st_ino)
            == (current.st_dev, current.st_ino))


def _read_open_record(fd: int):
    opened = os.fstat(fd)
    if opened.st_size >= 1024:
        return {}, opened
    os.lseek(fd, 0, os.SEEK_SET)
    return json.loads(os.read(fd, 1024).decode("utf-8")), opened


@contextmanager
def _reservation_mutex(root: Path, *, wait: bool = False):
    """Serialize guard-file operations without spanning backend startup.

    POSIX uses flock on a persistent sidecar. Native Windows uses the
    documented msvcrt.locking byte-range analogue; that platform path remains
    unverified. Nonblocking claimant acquisition lets callers retain their
    existing 30-second retry deadlines rather than adding an unbounded lock
    wait.
    """
    fd = os.open(root / _MUTEX_NAME, os.O_RDWR | os.O_CREAT, 0o600)
    locked = False
    try:
        if os.name == "nt":
            import msvcrt
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\0")
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
            except OSError:
                if wait:
                    raise
                raise _WouldStartElsewhere() from None
        else:
            import fcntl
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except BlockingIOError:
                raise _WouldStartElsewhere() from None
        locked = True
        yield
    finally:
        try:
            if locked:
                if os.name == "nt":
                    import msvcrt
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


@contextmanager
def startup_reservation(profile_name: str | None, *, inherit: str | None = None,
                        eng: Path | None = None):
    """One filesystem reservation per project, across independent CLI processes."""
    from ..uiserver.launch import core_dir
    root = core_dir(profile_name, eng)
    root.mkdir(parents=True, exist_ok=True)
    path = root / _GUARD_NAME
    inherited = False
    if inherit:
        with _reservation_mutex(root):
            try:
                if path.stat().st_size < 1024:
                    record = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(record, dict) and record.get("nonce") == inherit:
                        # The CLI that spawned us still owns this reservation.
                        inherited = True
            except (OSError, ValueError):
                pass
        if inherited:
            yield inherit
            return
    nonce = secrets.token_hex(16)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = None
    try:
        with _reservation_mutex(root):
            while fd is None:
                try:
                    fd = os.open(path, flags, 0o600)
                    break
                except FileExistsError:
                    stale_fd = None
                    try:
                        # Read and classify one opened generation.
                        stale_fd = os.open(path, os.O_RDONLY)
                        try:
                            record, _opened = _read_open_record(stale_fd)
                            pid = record.get("pid") if isinstance(record, dict) else None
                        except ValueError:
                            # A concurrent creator may be between create and write.
                            if os.fstat(stale_fd).st_mtime > time.time() - 1:
                                raise _WouldStartElsewhere() from None
                            pid = None
                        if _pid_alive(pid):
                            raise _WouldStartElsewhere()
                        # The profile mutex makes this identity check and unlink one
                        # generation operation relative to every competing claimant.
                        # Windows refuses to delete a file that is still open, so
                        # close our read handle first (the mutex keeps it atomic).
                        if _same_open_file(stale_fd, path):
                            os.close(stale_fd)
                            stale_fd = None
                            path.unlink()
                    except FileNotFoundError:
                        pass
                    finally:
                        if stale_fd is not None:
                            os.close(stale_fd)
            os.write(fd, json.dumps({"pid": os.getpid(), "nonce": nonce}).encode("utf-8"))
        try:
            yield nonce
        finally:
            try:
                with _reservation_mutex(root, wait=True):
                    record = json.loads(path.read_text(encoding="utf-8"))
                    if (_same_open_file(fd, path) and isinstance(record, dict)
                            and record.get("nonce") == nonce):
                        # Close before deleting: Windows cannot delete an open file.
                        os.close(fd)
                        fd = None
                        path.unlink()
            except (OSError, ValueError):
                pass
    finally:
        if fd is not None:
            os.close(fd)


class _WouldStartElsewhere(Exception):
    pass


class SharedCore:
    def __init__(self, *, profile_name: str | None, workspace: Path,
                 startup_timeout: float = 30.0, retry_interval: float = 0.15):
        self.profile_name = profile_name
        self.workspace = Path(workspace)
        self._eng: Path | None = None
        self.startup_timeout = startup_timeout
        self.retry_interval = max(0.02, retry_interval)
        self.process: subprocess.Popen | None = None
        self.core: RemoteCore | None = None

    @property
    def eng(self) -> Path:
        if self._eng is None:
            from ..cli import engagement_dir
            self._eng = engagement_dir(str(self.workspace))
        return self._eng

    def _discover(self) -> RemoteCore | None:
        from ..uiserver import launch
        record = launch.read_lock(self.profile_name, self.eng)
        live = False
        if isinstance(record, dict):
            try:
                live = launch._pid_alive(int(record.get("pid")))
            except (TypeError, ValueError, OSError):
                pass
        if launch.probe_lock(self.profile_name, self.eng) is None:
            if live:
                raise AttachError(
                    "Aura's local backend lock is live but its HTTP core is not healthy")
            return None
        # A live lock with bad identity/credentials is a hard failure, not
        # permission to create a competing backend for the same profile.
        return RemoteCore.discover(profile_name=self.profile_name,
                                   eng=self.eng)

    def _spawn(self, reservation: str | None = None) -> None:
        command = [sys.executable, "-m", "aura_agent", "--dir", str(self.workspace)]
        if self.profile_name is not None:
            command.extend(["--profile", self.profile_name])
        command.extend(["app", "--no-browser"])
        kwargs = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
            "cwd": str(self.workspace),
        }
        if os.name == "nt":
            kwargs["creationflags"] = 0x00000008 | 0x00000200
        else:
            kwargs["start_new_session"] = True
        if reservation is not None:
            kwargs["env"] = {**os.environ,
                             "AURA_CORE_STARTUP_RESERVATION": reservation}
        try:
            self.process = subprocess.Popen(command, **kwargs)
        except Exception as error:
            raise AttachError("could not start Aura's shared local backend") from error

    def _abandon_start(self) -> None:
        process, self.process = self.process, None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)

    def connect(self) -> RemoteCore:
        """Attach or create exactly one health-checked application backend."""
        try:
            existing = self._discover()
        except AttachError:
            raise
        if existing is not None:
            self.core = existing
            return existing
        deadline = time.monotonic() + self.startup_timeout
        while time.monotonic() < deadline:
            try:
                with startup_reservation(self.profile_name, eng=self.eng) as reservation:
                    existing = self._discover()
                    if existing is not None:
                        self.core = existing
                        return existing
                    self._spawn(reservation)
                    while time.monotonic() < deadline:
                        try:
                            existing = self._discover()
                        except AttachError:
                            self._abandon_start()
                            raise
                        if existing is not None:
                            self.core = existing
                            return existing
                        if self.process is not None and self.process.poll() is not None:
                            raise AttachError("Aura's local backend exited during startup")
                        time.sleep(self.retry_interval)
            except _WouldStartElsewhere:
                try:
                    existing = self._discover()
                except AttachError:
                    raise
                if existing is not None:
                    self.core = existing
                    return existing
                time.sleep(self.retry_interval)
        self._abandon_start()
        raise AttachError("timed out waiting for Aura's shared local backend")

    def close(self) -> None:
        """Close this face, never the shared application lifecycle."""
        # Keep the short-lived API client for explicit owned-service shutdown;
        # the TUI transport owns and closes its own network subscription.
        return None

    def shutdown(self, *, timeout: float = 10.0) -> bool:
        """Explicitly stop a backend created by this caller, via its public API."""
        process, core = self.process, self.core
        if process is None:
            return False
        error = None
        if core is not None:
            try:
                core.json("POST", "/api/v1/quit", {}, timeout=min(timeout, 5.0))
            except AttachError as exc:
                error = exc
        if process.poll() is None:
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                # This is a direct child created by this caller. Never collect
                # descendants by executable name or an unrelated provider process.
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                if error is not None:
                    raise error
        self.process = None
        self.core = None
        if error is not None:
            raise error
        return True
