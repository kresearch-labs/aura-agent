"""Small files that more than one Aura window may use at once (settings, keys).

On Windows a file can't be read or replaced for the moment another program has
it open, so both are tried again for a short while. `lock` lets one save finish
before the next one reads, across threads and Aura windows."""
from __future__ import annotations

import errno
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

_IS_WIN = os.name == "nt"
_WAIT_S = 2.0
_THREADS = threading.RLock()
_HELD: dict[str, int] = {}


def _patiently(action):
    """Run it; on Windows try again while another program is in the way."""
    end, pause = time.monotonic() + _WAIT_S, 0.001
    while True:
        try:
            return action()
        except PermissionError:
            if not _IS_WIN or time.monotonic() >= end:
                raise
            time.sleep(pause)
            pause = min(pause * 2, 0.1)


def read_text(path: Path) -> str:
    return _patiently(lambda: Path(path).read_text(encoding="utf-8"))


def replace(tmp: Path, path: Path) -> None:
    _patiently(lambda: os.replace(tmp, path))


def write_text(path: Path, text: str) -> None:
    """The whole new file lands, or the old one stays."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
        replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _take(fd: int) -> bool:
    """One try at the lock. True also where the disk has no locks at all."""
    try:
        if _IS_WIN:
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError as e:
        return e.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK)


@contextmanager
def lock(path: Path, wait_s: float = 10.0):
    """Hold `path` for one read-change-save. The same thread may nest it."""
    path = Path(path)
    key = os.path.normcase(os.path.abspath(path))
    with _THREADS:
        if _HELD.get(key):
            _HELD[key] += 1
            try:
                yield
            finally:
                _HELD[key] -= 1
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path.with_name(path.name + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            end = time.monotonic() + wait_s
            while not _take(fd):
                if time.monotonic() >= end:
                    raise TimeoutError(f"{path.name} is being saved by another Aura window")
                time.sleep(0.01)
            _HELD[key] = 1
            try:
                yield
            finally:
                _HELD.pop(key, None)
        finally:
            os.close(fd)                 # Closing gives the lock back
