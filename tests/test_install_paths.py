import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from app.utils.install_paths import (
    APP_EXECUTABLE_RELATIVE_PATH,
    is_app_bundle_layout,
    normalize_install_anchor,
    prepare_updater_runtime_copy,
    resolve_app_i18n_dir,
    resolve_install_root,
    resolve_main_executable,
    resolve_schedule_launch_command,
    resolve_updater_paths,
)


@pytest.mark.parametrize(
    "platform,filename,copy",
    [
        ("win32", "MFWUpdater.exe", "MFWUpdater1.exe"),
        ("linux", "MFWUpdater", "update/MFWUpdater1"),
        ("darwin", "MFWUpdater", "update/MFWUpdater1"),
    ],
)
def test_single_file_updater_and_delta_without_replacement(
    tmp_path, monkeypatch, platform, filename, copy
):
    monkeypatch.setattr("app.utils.install_paths.sys.platform", platform)
    official, runtime = resolve_updater_paths(tmp_path)
    assert official == tmp_path / filename
    assert runtime == tmp_path / copy
    with pytest.raises(FileNotFoundError, match="MFWUpdater"):
        prepare_updater_runtime_copy(tmp_path)
    official.write_bytes(b"first")
    assert prepare_updater_runtime_copy(tmp_path) == runtime
    assert runtime.read_bytes() == b"first"
    assert resolve_install_root(runtime) == tmp_path
    official.write_bytes(b"new")
    assert prepare_updater_runtime_copy(tmp_path) == runtime
    assert not official.exists()
    assert runtime.read_bytes() == b"new"
    assert prepare_updater_runtime_copy(tmp_path) == runtime


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_updater_directories_are_ignored(tmp_path, monkeypatch, platform):
    monkeypatch.setattr("app.utils.install_paths.sys.platform", platform)
    official, runtime = resolve_updater_paths(tmp_path)
    directory = tmp_path / "MFWUpdater1"
    directory.mkdir()
    nested = directory / official.name
    nested.write_bytes(b"unrelated")
    with pytest.raises(FileNotFoundError, match="MFWUpdater"):
        prepare_updater_runtime_copy(tmp_path)
    official.write_bytes(b"updater")
    assert prepare_updater_runtime_copy(tmp_path) == runtime
    assert runtime.read_bytes() == b"updater"
    assert nested.read_bytes() == b"unrelated"


def test_locked_runtime_is_not_deleted_before_replacement(tmp_path):
    official, runtime = resolve_updater_paths(tmp_path)
    official.write_bytes(b"new")
    runtime.parent.mkdir(exist_ok=True)
    runtime.write_bytes(b"usable")
    with (
        patch.object(Path, "replace", side_effect=PermissionError),
        pytest.raises(PermissionError),
    ):
        prepare_updater_runtime_copy(tmp_path)
    assert runtime.read_bytes() == b"usable"
    assert official.read_bytes() == b"new"


class InstallPathTests(unittest.TestCase):
    def test_resolves_flat_install_root(self):
        anchor = Path("release") / "MFW.exe"
        self.assertEqual(resolve_install_root(anchor), anchor.resolve().parent)

    def test_resolves_app_bundle_parent_as_install_root(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            anchor = root / "MFW.app" / APP_EXECUTABLE_RELATIVE_PATH
            anchor.parent.mkdir(parents=True)
            anchor.touch()

            self.assertTrue(is_app_bundle_layout(anchor))
            self.assertEqual(resolve_install_root(anchor), root.resolve())
            self.assertEqual(
                resolve_main_executable(root, anchor=anchor), anchor.resolve()
            )

    def test_normalizes_app_path_to_bundle_executable(self):
        app = Path("release") / "MFW.app"
        self.assertEqual(
            normalize_install_anchor(app),
            (app / APP_EXECUTABLE_RELATIVE_PATH).resolve(),
        )

    def test_schedule_uses_bundle_executable(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            executable = root / "MFW.app" / APP_EXECUTABLE_RELATIVE_PATH
            executable.parent.mkdir(parents=True)
            executable.touch()
            with (
                patch(
                    "app.utils.install_paths.resolve_install_anchor",
                    return_value=executable,
                ),
                patch("app.utils.install_paths.is_packed", return_value=True),
            ):
                command, arguments = resolve_schedule_launch_command(
                    "config-a", force_start=True
                )
            self.assertEqual(command, str(executable.resolve()))
            self.assertIn("--config-id=config-a", arguments)
            self.assertIn("--force-restart", arguments)

    def test_resolves_app_i18n_dir_for_dev_fallback(self):
        resolved = resolve_app_i18n_dir()
        expected = (Path(__file__).resolve().parents[1] / "app" / "i18n").resolve()
        self.assertEqual(resolved, expected)


if __name__ == "__main__":
    unittest.main()
