import ctypes
import errno
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import psutil
import pytest

from app.ipc.protocol import (
    IpcCommand,
    IpcResponse,
    IpcStatus,
    decode_request,
    encode_response,
)
from app.utils import single_instance
from app.utils.single_instance import (
    SingleInstanceGuard,
    process_matches_install_anchor,
)


class ProcessMatchesInstallAnchorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.anchor = Path(r"D:\MFW\MFW.exe").resolve()

    def test_matches_same_executable(self) -> None:
        self.assertTrue(
            process_matches_install_anchor(
                pid=100,
                exe=str(self.anchor),
                cmdline=[str(self.anchor)],
                anchor_path=self.anchor,
            )
        )

    def test_matches_macos_app_bundle_executable(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            anchor = Path(raw) / "MFW.app" / "Contents" / "MacOS" / "MFW"
            anchor.parent.mkdir(parents=True)
            anchor.touch()
            self.assertTrue(
                process_matches_install_anchor(
                    pid=101,
                    exe=str(anchor),
                    cmdline=[str(anchor)],
                    anchor_path=anchor,
                )
            )

    def test_cli_worker_and_unknown_roles_never_match(self):
        for args in (
            [],
            [str(self.anchor), "--cli", "run"],
            [str(self.anchor), "--agent-worker", "a.py"],
        ):
            self.assertFalse(
                process_matches_install_anchor(
                    pid=100,
                    exe=str(self.anchor),
                    cmdline=args,
                    anchor_path=self.anchor,
                )
            )

    def test_script_must_be_entry_not_data_or_updater_argument(self):
        anchor = Path("main.py").resolve()
        for executable, args, expected in (
            (sys.executable, [sys.executable, str(anchor)], True),
            (sys.executable, [sys.executable, "other.py", str(anchor)], False),
            ("MFWUpdater.exe", ["MFWUpdater.exe", str(anchor)], False),
            ("editor.exe", ["editor.exe", str(anchor)], False),
            (None, ["unknown", str(anchor)], False),
        ):
            assert (
                process_matches_install_anchor(
                    pid=101,
                    exe=executable,
                    cmdline=args,
                    anchor_path=anchor,
                )
                is expected
            )

    def test_relative_scripts_use_the_target_working_directory(self):
        anchor = Path("main.py").resolve()
        for cwd, expected in (
            (None, False),
            (anchor.parent, True),
            (anchor.parent / "other", False),
        ):
            assert (
                process_matches_install_anchor(
                    pid=101,
                    exe=sys.executable,
                    cmdline=[sys.executable, "main.py"],
                    anchor_path=anchor,
                    cwd=str(cwd) if cwd else None,
                )
                is expected
            )


@pytest.fixture
def guard(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    lock = SingleInstanceGuard(str(tmp_path / "MFW.exe"))
    try:
        yield lock
    finally:
        lock.close()


def test_endpoint_metadata_and_handover_do_not_release_the_new_lock(guard):
    anchor = str(guard.anchor)
    digest = hashlib.sha256(anchor.encode("utf-8")).hexdigest()[:16]
    assert guard.server_name == f"mfw_single_instance_{digest}"
    assert guard.lock_path.name == guard.server_name + ".lock"
    other = SingleInstanceGuard(anchor)
    with patch.object(psutil, "Process") as process:
        process.return_value.create_time.return_value = 2.25
        try:
            assert guard.acquire() and guard.acquire()
            assert not other.acquire()
            assert other.owner() == f"{os.getpid()} 2.25".encode()
            guard.close()
            assert other.acquire() and not guard.acquire()
        finally:
            other.close()


def test_io_error_is_not_reported_as_an_existing_instance(guard):
    with (
        patch.object(Path, "open", side_effect=PermissionError),
        pytest.raises(PermissionError),
    ):
        guard.acquire()
    target = "msvcrt.locking" if os.name == "nt" else "fcntl.flock"
    with patch(target, side_effect=OSError(errno.EIO, "disk")), pytest.raises(OSError):
        guard.acquire()


def test_activation_uses_short_timeout_and_accepts_pending(guard):
    with patch.object(single_instance, "LocalIpcClient") as client:
        client.return_value.activate.return_value = IpcResponse(
            IpcStatus.ACCEPTED, "request"
        )
        assert guard.try_activate()
        client.assert_called_once_with(guard.server_name, response_ms=500)


def test_old_owner_supports_shutdown_but_never_process_termination(guard):
    guard.lock_path.write_bytes(b"0")
    with (
        patch.object(guard, "shutdown") as shutdown,
        patch.object(
            single_instance, "is_running_with_admin_privileges", return_value=True
        ),
        patch.object(psutil, "Process") as process,
    ):
        assert guard.shutdown_owner(b"")
        assert shutdown.call_args.args == ("restart",)
        assert not guard.terminate_owner(b"")
        assert not guard.shutdown_owner(b"new")
        process.assert_not_called()


@pytest.mark.parametrize(
    "scenario",
    ["not_admin", "changed", "reused", "self", "worker", "corrupt", "denied"],
)
def test_termination_refuses_unverified_identity(guard, scenario):
    pid = os.getpid() if scenario == "self" else 123
    owner = b"invalid" if scenario == "corrupt" else f"{pid} 10".encode()
    process = Mock(pid=pid)
    process.create_time.return_value = 42 if scenario == "reused" else 10
    process.exe.return_value = str(guard.anchor)
    process.cmdline.return_value = [str(guard.anchor)]
    if scenario == "worker":
        process.cmdline.return_value.append("--agent-worker")
    if scenario == "denied":
        process.exe.side_effect = psutil.AccessDenied(pid)
    with (
        patch.object(guard, "acquire", return_value=False),
        patch.object(
            guard, "owner", return_value=b"other" if scenario == "changed" else owner
        ),
        patch.object(
            single_instance,
            "is_running_with_admin_privileges",
            return_value=scenario != "not_admin",
        ),
        patch.object(psutil, "Process", return_value=process),
    ):
        assert not guard.terminate_owner(owner)
        process.terminate.assert_not_called()
        process.kill.assert_not_called()


@pytest.mark.parametrize("changed", [True, False])
def test_process_identity_is_rechecked_before_escalating(guard, changed):
    owner = b"123 10"
    process = Mock(pid=123)
    process.create_time.return_value = 10
    process.exe.return_value = str(guard.anchor)
    process.cmdline.return_value = [str(guard.anchor)]
    process.wait.side_effect = [psutil.TimeoutExpired(5), 0]
    with (
        patch.object(guard, "acquire", return_value=False),
        patch.object(guard, "owner", side_effect=[owner, b"new" if changed else owner]),
        patch.object(
            single_instance, "is_running_with_admin_privileges", return_value=True
        ),
        patch.object(psutil, "Process", return_value=process),
    ):
        assert guard.terminate_owner(owner)
        process.terminate.assert_called_once_with()
        assert process.kill.call_count == (0 if changed else 1)


@pytest.mark.parametrize("packed", [True, False])
def test_explicit_elevation_keeps_arguments_and_reports_denial(tmp_path, packed):
    anchor = tmp_path / "folder with spaces" / ("MFW.exe" if packed else "main.py")
    args = ["--config-id=a b", "--", "-platform", "offscreen"]
    windll = Mock()
    execute = windll.shell32.ShellExecuteW
    execute.return_value = 5
    with (
        patch.object(sys, "platform", "win32"),
        patch.object(single_instance, "is_packed", return_value=packed),
        patch.object(ctypes, "windll", windll, create=True),
        pytest.raises(OSError),
    ):
        single_instance.launch_as_admin(anchor, args)
    execute.assert_called_once_with(
        None,
        "runas",
        str(anchor) if packed else sys.executable,
        subprocess.list2cmdline(args if packed else [str(anchor), *args]),
        str(anchor.parent),
        1,
    )


@pytest.mark.parametrize("result", ["changed", "same", "released", "read_error"])
def test_shutdown_checks_connected_owner_before_writing(guard, result):
    owner = b"123 10"
    socket = Mock()
    socket.bytesToWrite.return_value = 0
    socket.write.side_effect = len
    socket.readAll.side_effect = lambda: encode_response(
        IpcResponse.ok(decode_request(socket.write.call_args.args[0]))
    )
    after_connect = {"changed": b"new", "read_error": PermissionError}.get(
        result, owner
    )
    with (
        patch("PySide6.QtNetwork.QLocalSocket", return_value=socket),
        patch.object(guard, "acquire", return_value=result == "released"),
        patch.object(guard, "owner", side_effect=[owner, after_connect]),
    ):
        if result == "read_error":
            with pytest.raises(PermissionError):
                guard.shutdown_owner(owner)
        else:
            assert guard.shutdown_owner(owner) == (result == "same")
    socket.waitForConnected.assert_called_once_with(800)
    socket.disconnectFromServer.assert_called_once()
    if result == "same":
        socket.write.assert_called_once()
        request = decode_request(socket.write.call_args.args[0])
        assert request.command == IpcCommand.SHUTDOWN
        assert request.params == {"reason": "restart"}
    else:
        socket.write.assert_not_called()


def test_ipc_closes_before_unlock_even_when_server_close_fails(guard):
    other = SingleInstanceGuard(str(guard.anchor))
    with (
        patch.object(single_instance, "LocalIpcServer") as server,
        patch.object(psutil, "Process") as process,
    ):
        process.return_value.create_time.return_value = 3.5

        def close_server():
            assert not other.acquire()
            raise OSError("failed to close")

        server.return_value.close.side_effect = close_server
        try:
            with pytest.raises(RuntimeError):
                guard.start_activation_server(None, None)
            server.assert_not_called()
            assert guard.acquire()
            assert guard.start_activation_server(None, None)
            with pytest.raises(OSError):
                guard.close()
            assert other.acquire()
            guard.close()
            server.return_value.close.assert_called_once()
        finally:
            other.close()
