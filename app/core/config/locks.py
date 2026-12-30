"""Cooperative file locks. The lock file survives atomic replaces and process exits."""

from __future__ import annotations

from contextlib import contextmanager
import errno
import hashlib
import os
from pathlib import Path
from tempfile import gettempdir
from threading import Lock
import time
from typing import BinaryIO, Iterator

if os.name == "nt":
    import msvcrt
    import pywintypes
    import win32con
    import win32file
    import winerror
else:
    import fcntl


class ConfigBusy(RuntimeError):
    """Another execution already owns this configuration."""


def validate_id(value: str) -> str:
    # The ID is a filename component, never a user-supplied path.
    if (
        not isinstance(value, str)
        or not value
        or value.endswith((".", " "))
        or any(ord(c) < 32 or c in r'\/:*?"<>|' for c in value)
        or Path(value).is_reserved()
    ):
        raise ValueError("Invalid configuration ID")
    return value


_guard = Lock()
_held: set[Path] = set()


def _try_lock(stream: BinaryIO, shared: bool) -> bool:
    if os.name == "nt":
        # msvcrt.locking maps read locks to exclusive locks on Windows.
        flags = win32con.LOCKFILE_FAIL_IMMEDIATELY
        if not shared:
            flags |= win32con.LOCKFILE_EXCLUSIVE_LOCK
        try:
            win32file.LockFileEx(
                msvcrt.get_osfhandle(stream.fileno()),
                flags,
                1,
                0,
                pywintypes.OVERLAPPED(),
            )
        except pywintypes.error as exc:
            if exc.winerror == winerror.ERROR_LOCK_VIOLATION:
                return False
            raise OSError(exc.winerror, exc.strerror) from exc
        return True
    try:
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        fcntl.flock(stream, mode | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return False
        raise
    return True


@contextmanager
def _file_lock(path: Path, *, wait: bool, shared: bool = False) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Use a stable inode. No PID checks, truncation, deletion or lock inheritance.
    with path.open("a+b") as stream:
        stream.seek(0)
        while not _try_lock(stream, shared):
            if not wait:
                raise ConfigBusy(path.stem)
            time.sleep(0.01)
        try:
            yield
        finally:
            if os.name == "nt":
                win32file.UnlockFileEx(
                    msvcrt.get_osfhandle(stream.fileno()), 1, 0, pywintypes.OVERLAPPED()
                )
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


@contextmanager
def execution_lock(configs_dir: Path, config_id: str) -> Iterator[None]:
    """Reserve a config from before its snapshot until native cleanup and save."""
    path = configs_dir.resolve() / ".locks" / (validate_id(config_id) + ".run")
    with _guard:
        if path in _held:
            raise ConfigBusy(config_id)
        _held.add(path)
    try:
        with _file_lock(path, wait=False):
            yield
    finally:
        with _guard:
            _held.remove(path)


def write_lock(target: Path):
    """Only hold while reading, merging and replacing one JSON file."""
    return _file_lock(target.parent / ".locks" / (target.name + ".write"), wait=True)


def bundle_lock(bundle: Path, *, update: bool = False):
    """Runs and live previews share a bundle. An in-place update needs it exclusively."""
    path = bundle.resolve()
    if path.name.lower() in {"interface.json", "interface.jsonc"}:
        path = path.parent
    key = hashlib.sha256(os.fsencode(os.path.normcase(path))).hexdigest()
    return _file_lock(
        Path(gettempdir()) / "mfw-bundles" / key, wait=False, shared=not update
    )
