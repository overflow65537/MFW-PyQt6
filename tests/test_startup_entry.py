"""Isolated entry routing, lock handover and cleanup under partial startup."""

import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

import main
from app import desktop_entry as entry
from app.utils.startup_strategy import Recovery

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("role", ["--cli", "--agent-worker"])
def test_roles_import_no_desktop_and_keep_their_working_directory(tmp_path, role):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    script = tmp_path / "main.py"
    shutil.copyfile(ROOT / "main.py", script)
    (tmp_path / "sitecustomize.py").write_text(
        """import sys
class Check:
    def find_spec(self, name, *_):
        if name.startswith(("app.desktop", "app.ipc", "app.view", "PySide", "PyQt", "qasync", "qfluentwidgets")):
            raise RuntimeError("unexpected desktop import: " + name)
sys.meta_path.insert(0, Check())
""",
        encoding="utf-8",
    )
    worker = bundle / "worker.py"
    worker.write_text(
        """import sys
from pathlib import Path
from app.utils import startup_strategy
assert Path.cwd() == Path(__file__).parent
assert sys.argv[1:] == ["arg with spaces", "connection"]
print("worker ready")
""",
        encoding="utf-8",
    )
    args = (
        ["config", "list"]
        if role == "--cli"
        else [str(worker), "arg with spaces", "connection"]
    )
    env = {
        **os.environ,
        "MFW_WORKER_HOST_PID": "",
        "PYTHONPATH": os.pathsep.join((str(tmp_path), str(ROOT))),
    }
    result = subprocess.run(
        [sys.executable, str(script), role, *args],
        cwd=bundle,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ("[]" if role == "--cli" else "worker ready")
    assert not (tmp_path / "config").exists()


def test_fatal_dialog_failure_prints_original_traceback(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])
    monkeypatch.setattr(main, "resolve_install_anchor", lambda: tmp_path / "main.py")
    with (
        patch.object(entry, "run_desktop", side_effect=RuntimeError("startup failed")),
        patch.object(
            entry.StartupDialogManager, "show_exception", side_effect=RuntimeError
        ),
    ):
        assert main.main() == 1
    assert "RuntimeError: startup failed" in capsys.readouterr().err


@pytest.fixture
def desktop(monkeypatch):
    app = QApplication.instance() or QApplication([])
    guard = Mock()
    guard.owner.return_value = b"original"
    guard.acquire.return_value = False
    guard.shutdown_owner.return_value = True
    dialogs = entry.StartupDialogManager()
    dialogs.show_deprecated_cli = Mock()
    dialogs.show_stale_instance_recovery_failed = Mock(return_value=False)
    monkeypatch.setattr(entry, "SingleInstanceGuard", Mock(return_value=guard))
    monkeypatch.setattr(entry, "StartupDialogManager", Mock(return_value=dialogs))
    calls = Mock()
    calls.create_gui.return_value = app
    calls.run_owner.return_value = 0
    monkeypatch.setattr(entry, "_create_gui", calls.create_gui)
    monkeypatch.setattr(entry, "install_translations", Mock())
    monkeypatch.setattr(entry, "init_language_on_first_run", calls.init_language)
    monkeypatch.setattr(
        entry, "is_running_with_admin_privileges", Mock(return_value=False)
    )
    monkeypatch.setattr(entry, "launch_as_admin", calls.launch_as_admin)
    monkeypatch.setattr(entry, "_run_owner", calls.run_owner)
    monkeypatch.setattr(
        sys,
        "argv",
        ["main.py", "--force-restart", "-dev", "--", "-platform", "offscreen"],
    )
    return guard, dialogs, calls


def test_normal_start_owns_the_lock_even_if_restart_requested(desktop, tmp_path):
    guard, dialogs, calls = desktop
    guard.acquire.return_value = True
    assert entry.run_desktop(tmp_path) == 0
    calls.create_gui.assert_called_once_with(["-platform", "offscreen"])
    calls.run_owner.assert_called_once()
    dialogs.show_deprecated_cli.assert_called_once()
    guard.shutdown_owner.assert_not_called()
    guard.close.assert_called_once()


def test_handover_finishes_immediately_and_does_not_quit_next_event_loop(
    desktop, tmp_path
):
    guard, dialogs, calls = desktop
    guard.acquire.side_effect = [False, False, True]

    original = QApplication.quitOnLastWindowClosed()

    def run(app, loop, *args):
        assert app.quitOnLastWindowClosed() == original
        QTimer.singleShot(0, loop.stop)
        loop.run_forever()
        return 0

    calls.run_owner.side_effect = run
    assert entry.run_desktop(tmp_path) == 0
    dialogs.show_deprecated_cli.assert_called_once()
    guard.shutdown_owner.assert_called_once_with(b"original")
    guard.close.assert_called_once()
    calls.init_language.assert_called_once()


def test_failure_in_desktop_handover_always_releases_guard(desktop, tmp_path):
    guard, _, calls = desktop
    guard.shutdown_owner.side_effect = OSError("transport error")
    with pytest.raises(OSError):
        entry.run_desktop(tmp_path)
    guard.close.assert_called_once()
    calls.init_language.assert_not_called()


@pytest.mark.parametrize(
    "choice,owner,count",
    [(False, b"original", 0), (True, b"original", 1), (True, b"new", 0)],
)
def test_only_explicit_recovery_choice_can_request_elevation(
    desktop, tmp_path, choice, owner, count
):
    guard, dialogs, calls = desktop
    guard.owner.side_effect = [b"original", owner]
    dialogs.show_stale_instance_recovery_failed.return_value = choice
    calls.launch_as_admin.side_effect = OSError("cancelled")
    with patch.object(
        entry, "recover_instance", AsyncMock(return_value=Recovery.FAILED)
    ):
        assert entry.run_desktop(tmp_path) == 1
    assert calls.launch_as_admin.call_count == count
    calls.init_language.assert_not_called()
    calls.run_owner.assert_not_called()


@pytest.mark.parametrize("failure", ["ipc", "qt"])
def test_failed_reuse_does_not_create_a_gui_or_attempt_recovery(
    desktop, monkeypatch, tmp_path, failure
):
    guard, dialogs, calls = desktop
    if failure == "ipc":
        guard.activate.side_effect = RuntimeError
    else:
        core = Mock()
        core.instance.side_effect = RuntimeError
        monkeypatch.setattr(entry, "QCoreApplication", core)
    monkeypatch.setattr(sys, "argv", ["main.py", "--reuse-existing", "--force-restart"])
    assert entry.run_desktop(tmp_path) == 3
    calls.create_gui.assert_not_called()
    calls.init_language.assert_not_called()
    dialogs.show_deprecated_cli.assert_not_called()
    guard.shutdown_owner.assert_not_called()
    guard.close.assert_called_once()


@pytest.mark.parametrize("failure", ["none", "construct", "show", "shutdown"])
def test_window_teardown_runs_in_order_even_when_startup_or_shutdown_fails(failure):
    events = []
    app, guard, window, dispatcher = Mock(), Mock(), Mock(), Mock()
    loop = asyncio.new_event_loop()
    pending = []

    async def background():
        try:
            await asyncio.Event().wait()
        finally:
            events.append("cancelled")

    def show():
        if failure == "show":
            raise RuntimeError
        pending.append(loop.create_task(background()))
        loop.call_soon(loop.stop)

    async def finish():
        events.append("finished")
        if failure == "shutdown":
            raise RuntimeError

    window.show.side_effect = show
    window.finish_shutdown = finish
    dispatcher.close = AsyncMock(side_effect=lambda: events.append("dispatcher"))
    create = Mock(
        return_value=window,
        side_effect=RuntimeError if failure == "construct" else None,
    )
    modules = {
        "app.desktop.app_command_dispatcher": SimpleNamespace(
            AppCommandDispatcher=Mock(return_value=dispatcher)
        ),
        "app.view.main_window.assembly": SimpleNamespace(
            create_window=create,
            dispose_window=lambda w: events.append("disposed"),
        ),
        "app.utils.gpu_cache": SimpleNamespace(gpu_cache=Mock()),
    }
    try:
        with patch.dict(sys.modules, modules):
            if failure == "none":
                entry._run_window(app, loop, guard, Mock())
            else:
                with pytest.raises(RuntimeError):
                    entry._run_window(app, loop, guard, Mock())
    finally:
        loop.close()
    if failure == "construct":
        assert events == ["dispatcher"]
    elif failure == "show":
        assert events == ["finished", "dispatcher", "disposed"]
    else:
        assert events == ["finished", "dispatcher", "cancelled", "disposed"]


@pytest.mark.parametrize("download", [True, False])
def test_missing_windows_runtime_only_opens_download_after_a_choice(download):
    dialogs = Mock()
    dialogs.show_vcredist_missing.return_value = download
    library = Mock()
    library.version.side_effect = OSError("MSVCP140.dll")
    modules = {
        "maa.context": SimpleNamespace(Context=Mock()),
        "maa.custom_action": SimpleNamespace(CustomAction=Mock()),
        "maa.custom_recognition": SimpleNamespace(CustomRecognition=Mock()),
        "maa.library": SimpleNamespace(Library=library),
    }
    with (
        patch.dict(sys.modules, modules),
        patch.object(sys, "platform", "win32"),
        patch.object(entry, "QDesktopServices") as desktop_services,
    ):
        assert not entry._load_runtime(dialogs)
        assert desktop_services.openUrl.call_count == int(download)
        library.version.side_effect = OSError("invalid data")
        with pytest.raises(OSError, match="invalid data"):
            entry._load_runtime(dialogs)
        dialogs.show_vcredist_missing.assert_called_once()


@pytest.mark.parametrize("failure", ["runtime", "key", "window"])
def test_owner_closes_crash_log_and_restores_exception_hook_on_failure(
    monkeypatch, tmp_path, failure
):
    monkeypatch.chdir(tmp_path)
    original = sys.excepthook
    crypto = Mock()
    if failure == "key":
        crypto.ensure_key_exists.side_effect = OSError
    with (
        patch.dict(
            sys.modules, {"app.utils.crypto": SimpleNamespace(crypto_manager=crypto)}
        ),
        patch.object(entry, "faulthandler") as faults,
        patch.object(entry, "_load_runtime", return_value=failure != "runtime"),
        patch.object(entry, "_run_window", side_effect=OSError) as window,
    ):
        if failure == "runtime":
            assert entry._run_owner(*(Mock() for _ in range(5))) == 1
        else:
            with pytest.raises(OSError):
                entry._run_owner(*(Mock() for _ in range(5)))
        assert window.call_count == int(failure == "window")
        faults.disable.assert_called_once()
        assert faults.enable.call_args.kwargs["file"].closed
        assert sys.excepthook is original
