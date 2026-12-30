"""Cooperative file locks. The lock file survives atomic replaces and process exits."""

from __future__ import annotations

from contextlib import contextmanager
import errno
import os
from pathlib import Path
from threading import Lock
import time
from typing import BinaryIO, Iterator

if os.name == "nt":
    import msvcrt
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


def _try_lock(stream: BinaryIO) -> bool:
    try:
        if os.name == "nt":
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return False
        raise
    return True


@contextmanager
def _file_lock(path: Path, *, wait: bool) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Use a stable inode. No PID checks, truncation, deletion or lock inheritance.
    with path.open("a+b") as stream:
        stream.seek(0)
        while not _try_lock(stream):
            if not wait:
                raise ConfigBusy(path.stem)
            time.sleep(0.01)
        try:
            yield
        finally:
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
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
