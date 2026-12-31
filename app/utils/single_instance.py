"""Desktop lock ownership and the matching local IPC endpoint."""

import errno
import hashlib
import os
import subprocess
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

import psutil

from app.ipc.local_client import LocalIpcClient
from app.ipc.local_server import LocalIpcServer
from app.utils.install_paths import is_packed, normalize_install_anchor
from app.utils.logger import logger


def _same_path(a: str | Path, b: Path) -> bool:
    try:
        return normalize_install_anchor(a) == normalize_install_anchor(b)
    except (OSError, ValueError):
        if os.name == "nt":
            return os.path.normcase(str(a)) == os.path.normcase(str(b))
        return False


def _is_updater_process_name(name: str) -> bool:
    lowered = name.lower()
    return lowered in {"mfwupdater", "mfwupdater.exe"} or lowered.startswith(
        "mfwupdater."
    )


def process_matches_install_anchor(
    *,
    pid: int,
    exe: str | None,
    cmdline: list[str],
    anchor_path: Path,
    cwd: str | None = None,
) -> bool:
    """判断进程是否为同一安装目录下的 MFW 主程序（不含更新器）。"""
    if pid <= 0 or pid == os.getpid() or not exe:
        return False

    if not cmdline or any(flag in cmdline for flag in ("--cli", "--agent-worker")):
        return False
    if _is_updater_process_name(Path(exe).name):
        return False
    if anchor_path.suffix != ".py":
        return _same_path(exe, anchor_path)
    # An editor can also have the script as its first argument.
    if len(cmdline) < 2 or not _same_path(exe, Path(sys.executable)):
        return False
    script = Path(cmdline[1])
    if not script.is_absolute():
        if not cwd:
            return False
        script = Path(cwd) / script
    return _same_path(script, anchor_path)


def is_running_with_admin_privileges() -> bool:
    try:
        if os.name == "nt":
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        return os.geteuid() == 0
    except (AttributeError, OSError):
        return False


def launch_as_admin(anchor: Path, args: list[str]) -> None:
    """Called only for an explicit elevation choice in the Windows dialog."""
    if sys.platform != "win32":
        return
    import ctypes

    packed = is_packed()
    executable = anchor if packed else Path(sys.executable)
    parameters = args if packed else [str(anchor), *args]
    result = ctypes.windll.shell32.ShellExecuteW(
        None,
        "runas",
        str(executable),
        subprocess.list2cmdline(parameters),
        str(anchor.parent),
        1,
    )
    if result <= 32:
        raise OSError(f"ShellExecuteW failed with code {result}")


def _lock_first_byte(stream) -> bool:
    """Only lock contention means that another desktop may be running."""
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return False
        raise
    return True


class SingleInstanceGuard(LocalIpcClient):
    """The same handle is retained from successful handover through GUI teardown."""

    def __init__(self, instance_key: str):
        digest = hashlib.sha256(str(instance_key).encode("utf-8")).hexdigest()[:16]
        super().__init__(f"mfw_single_instance_{digest}")
        self.anchor = normalize_install_anchor(instance_key)
        self.lock_path = Path(tempfile.gettempdir()) / f"{self.server_name}.lock"
        self._stream = None
        self._server = None

    def acquire(self) -> bool:
        if self._stream is not None:
            return True
        stream = self.lock_path.open("a+b", buffering=0)
        try:
            if stream.seek(0, os.SEEK_END) == 0:
                stream.write(b"0")
            stream.seek(0)
            if not _lock_first_byte(stream):
                return False

            # Never leave a previous owner's identity on a newly acquired lock.
            stream.truncate(1)
            try:
                started = psutil.Process().create_time()
            except psutil.Error:
                logger.warning("Desktop restart metadata unavailable", exc_info=True)
            else:
                stream.write(f"{os.getpid()} {started}".encode("ascii"))
            self._stream = stream
            return True
        finally:
            if self._stream is None:
                stream.close()

    def owner(self) -> bytes:
        """Opaque snapshot. Old desktops only wrote a reserved byte."""
        with self.lock_path.open("rb", buffering=0) as stream:
            stream.seek(1)
            return stream.read(96)

    def try_activate(self) -> bool:
        return LocalIpcClient(self.server_name, response_ms=500).activate().succeeded

    def shutdown_owner(self, owner: bytes) -> bool:
        if self.owner() != owner:
            return False
        response = self.shutdown(
            "restart", before_send=lambda: not self.acquire() and self.owner() == owner
        )
        # IPC acceptance does not imply release. Always wait for the real lock.
        return response.code != "endpoint_changed"

    def _verified_process(self, owner: bytes):
        pid, started = owner.decode("ascii").split()
        process = psutil.Process(int(pid))
        if process.create_time() != float(started):
            return None
        if not process_matches_install_anchor(
            pid=process.pid,
            exe=process.exe(),
            cmdline=process.cmdline(),
            anchor_path=self.anchor,
            cwd=process.cwd() if self.anchor.suffix == ".py" else None,
        ):
            return None
        if self.acquire() or self.owner() != owner:
            return None
        return process

    def terminate_owner(self, owner: bytes) -> bool:
        """Only the original, verified and still competing desktop may be stopped."""
        if not owner or not is_running_with_admin_privileges():
            return False
        try:
            process = self._verified_process(owner)
            if process is None:
                return False
            process.terminate()
            try:
                process.wait(timeout=5)
            except psutil.TimeoutExpired:
                process = self._verified_process(owner)
                if process is not None:
                    process.kill()
                    with suppress(psutil.TimeoutExpired):
                        process.wait(timeout=5)
            return True
        except (ValueError, OverflowError, psutil.Error):
            logger.warning("Cannot verify or stop the original desktop", exc_info=True)
            return False

    def start_activation_server(self, parent, handler) -> bool:
        if self._stream is None or self._server is not None:
            raise RuntimeError("Only the lock owner can start one IPC server")
        self._server = LocalIpcServer(self.server_name, parent)
        self._server.set_command_handler(handler)
        return self._server.start()

    def close(self) -> None:
        server, self._server = self._server, None
        try:
            if server is not None:
                server.close()
        finally:
            # Closing the descriptor releases the Windows or POSIX file lock.
            if self._stream is not None:
                self._stream.close()
                self._stream = None
