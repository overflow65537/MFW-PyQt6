"""Standard streams for CLI and worker roles of a windowed Windows executable."""

from __future__ import annotations

from contextlib import contextmanager
import io
import os
import sys


def prepare_streams(*, attach: bool):
    from app.utils.install_paths import is_packed

    if sys.platform == "win32" and is_packed():
        _windows_streams(attach)
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def _windows_streams(attach: bool):
    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetStdHandle.argtypes = (wintypes.DWORD,)
    kernel.GetStdHandle.restype = wintypes.HANDLE
    kernel.GetFileType.argtypes = (wintypes.HANDLE,)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.DuplicateHandle.argtypes = (
        wintypes.HANDLE,
        wintypes.HANDLE,
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.HANDLE),
        wintypes.DWORD,
        wintypes.BOOL,
        wintypes.DWORD,
    )
    process = kernel.GetCurrentProcess()
    # Preserve pipes/files even if AttachConsole resets the process handles.
    streams = (("stdin", -10), ("stdout", -11), ("stderr", -12))
    redirects = {}
    for name, number in streams:
        handle = kernel.GetStdHandle(number)
        if handle and kernel.GetFileType(handle) in (1, 3):
            duplicate = wintypes.HANDLE()
            if kernel.DuplicateHandle(
                process, handle, process, ctypes.byref(duplicate), 0, False, 2
            ):
                redirects[name] = duplicate.value
    if attach and not kernel.GetConsoleWindow():
        kernel.AttachConsole(-1)
    for name, number in streams:
        mode = "r" if name == "stdin" else "w"
        redirected = redirects.get(name)
        if redirected:
            flags = os.O_BINARY | (os.O_RDONLY if name == "stdin" else os.O_WRONLY)
            target = msvcrt.open_osfhandle(redirected, flags)
        elif attach and kernel.GetConsoleWindow():
            target = "CONIN$" if name == "stdin" else "CONOUT$"
        else:
            continue
        stream = open(target, mode, encoding="utf-8", errors="replace", buffering=1)
        setattr(sys, name, stream)

    # Only the CLI owns the attached console. Its Python output uses the
    # duplicated handle above. Native DLLs can still write to the CRT's fd 1
    # or look up STD_OUTPUT_HANDLE directly (e.g. MuMu's capture plugin).
    if attach and sys.stdout and sys.stderr and sys.stdout.fileno() != 1:
        error_fd = sys.stderr.fileno()
        os.dup2(error_fd, 1)
        kernel.SetStdHandle.argtypes = (wintypes.DWORD, wintypes.HANDLE)
        kernel.SetStdHandle(-11, msvcrt.get_osfhandle(error_fd))


@contextmanager
def machine_output():
    """Reserve stdout for JSON including when a native dependency prints to fd 1."""
    original = sys.stdout
    original.flush()
    saved = None
    try:
        if original.fileno() == 1:
            saved = os.dup(1)
            os.dup2(sys.stderr.fileno(), 1)
            output = io.open(saved, "w", encoding="utf-8", closefd=False, buffering=1)
        else:
            output = original
    except (io.UnsupportedOperation, OSError, ValueError, AttributeError):
        output = original
    sys.stdout = sys.stderr
    try:
        yield output
    finally:
        sys.stdout = original
        if saved is not None:
            if output is not original:
                output.close()
            os.dup2(saved, 1)
            os.close(saved)
