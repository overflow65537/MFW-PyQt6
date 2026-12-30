"""Exercise actual installer arguments without starting a process."""

from unittest.mock import Mock, patch

import pytest

from app.desktop import installer
from mfw_cli import FLAG_DIRECT_RUN


@pytest.mark.parametrize("admin", [True, False])
def test_updater_starts_at_install_root_with_named_parent_and_flags(
    tmp_path, monkeypatch, admin
):
    runtime = tmp_path / "MFWUpdater1"
    runtime.mkdir()
    executable = runtime / "updater.exe"
    executable.touch()
    parent = tmp_path / "custom name.exe"
    parent.touch()
    monkeypatch.setattr(installer, "resolve_install_root", lambda: tmp_path)
    monkeypatch.setattr(installer, "resolve_install_anchor", lambda: parent)
    monkeypatch.setattr(
        installer, "resolve_updater_paths", lambda _: (runtime, executable)
    )
    monkeypatch.setattr(installer, "prepare_updater_runtime_copy", Mock())
    monkeypatch.setattr(installer, "_is_running_with_admin_privileges", lambda: admin)
    shell = Mock()
    monkeypatch.setattr(installer, "_start_windows_process_with_admin", shell)
    with (
        patch.object(installer.sys, "platform", "win32"),
        patch.object(installer.subprocess, "Popen") as popen,
    ):
        installer.install_pending(direct=True)
    if admin:
        path, args = shell.call_args.args
        assert path == executable
        cwd = str(shell.call_args.kwargs["working_dir"])
        popen.assert_not_called()
    else:
        shell.assert_not_called()
        args = popen.call_args.args[0]
        cwd = popen.call_args.kwargs["cwd"]
        assert args[0] == str(executable)
    assert cwd == str(tmp_path)
    assert FLAG_DIRECT_RUN in args and "--parent-pid" in args
    assert str(parent) in args and parent.name in args
