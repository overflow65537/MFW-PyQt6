from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication

from app.common.constants import _CONTROLLER_
from app.desktop.controller_fields import controller_profiles, project_controller
from app.view.task_interface.components.option_widget_mixin.controller_setting_mixin import (
    ControllerSettingWidget,
)


def controllers():
    return [
        {"name": "Android #1", "label": "Same", "type": "Adb"},
        {"name": "Android #2", "label": "Same", "type": "Adb"},
        {
            "name": "Win",
            "type": "Win32",
            "win32": {"mouse": "SendMessageWithCursorPos", "window_regex": "Window"},
        },
        {
            "name": "Gamepad",
            "type": "Gamepad",
            "gamepad": {"gamepad_type": "DS4", "class_regex": "Example"},
        },
        {"name": "Mac", "type": "MacOS", "macos": {"title_regex": "Only"}},
        {"name": "Mobile", "type": "PlayCover", "playcover": {"uuid": "test"}},
        {"name": "Linux", "type": "Linux", "linux": {"weston_socket_path": "weston"}},
        {"name": "Wayland", "type": "WlRoots"},
        {"name": "Library", "type": "Custom"},
    ]


@pytest.mark.parametrize(
    "platform,expected",
    [
        ("win32", {"Win", "Gamepad"}),
        ("darwin", {"Mac", "Mobile"}),
        ("linux", {"Wayland", "Linux"}),
    ],
)
def test_platform_projection(platform, expected):
    spec = {"controller": controllers()}
    profiles = {p.name: p for p in controller_profiles(spec, platform)}
    assert profiles.keys() == {"Android #1", "Android #2", "Library"} | expected
    assert profiles["Android #1"].label == profiles["Android #2"].label
    if platform == "win32":
        assert profiles["Win"].window_regex == "Window"
        assert profiles["Gamepad"].class_regex == "Example"
        assert profiles["Gamepad"].defaults["gamepad_type"] == 1
        assert profiles["Win"].defaults["mouse_input_methods"] == 32
    elif platform == "darwin":
        assert profiles["Mac"].title_regex == "Only"
        assert profiles["Mobile"].defaults["uuid"] == "test"
        assert (
            project_controller(profiles["Mobile"], {"address": "dev"})[
                "playcover_address"
            ]
            == "dev"
        )
    else:
        assert (
            project_controller(profiles["Linux"], {})["linux_weston_socket_path"]
            == "weston"
        )
        assert (
            project_controller(profiles["Wayland"], {"wlr_socket_path": "wl"})[
                "wlroots_socket_path"
            ]
            == "wl"
        )


def test_selection_with_duplicate_labels_one_commit_and_rollback(editor):
    c, _, _ = editor
    spec = c._task_service.interface
    spec["controller"].extend(controllers())
    spec["resource"][0]["controller"] = "Offline"
    spec["resource"].append(
        {"name": "Next", "controller": ["Android #1", "Android #2"]}
    )
    assert c.options.select_task(c.tasks.target, _CONTROLLER_)
    old = c.options.binding
    with patch.object(
        c._config_repo, "save_config", wraps=c._config_repo.save_config
    ) as save:
        widget = ControllerSettingWidget(c)
        widget.create_settings()
        QApplication.processEvents()
        save.assert_not_called()
        combo = widget.resource_setting_widgets["ctrl_combo"]
        combo.setCurrentIndex(combo.findData("Android #2"))
        save.assert_called_once()
        assert c.options.binding.resource == "Next"
        assert c.options.binding.controller == "Android #2"
        assert not c.options.update_controller_selection(old, "Android #1")
        assert not c.options.update_controller_device(old, "D", {"address": "old"})
        save.return_value = False
        combo.setCurrentIndex(combo.findData("Android #1"))
        assert combo.itemData(combo.currentIndex()) == "Android #2"
        assert c.options.binding.controller == "Android #2"
    widget.deleteLater()


def test_controller_draft_stays_on_controller_and_agent_timeout_validates(editor):
    c, _, _ = editor
    c._task_service.interface["controller"].extend(controllers())
    assert c.options.select_task(c.tasks.target, _CONTROLLER_)
    api = c.options
    assert api.update_controller_selection(api.binding, "Android #1")
    first = api.binding
    assert not api.update_controller_field(first, "linux_wlr_socket_path", "oops")
    with patch.object(c._config_repo, "save_config", return_value=False):
        assert not api.update_controller_field(first, "address", "draft")
    assert api.update_controller_field(first, "adb_wait_time", "0")
    assert api.get_options()["Android #1"]["address"] == ""
    assert not api.update_controller_options(first, "agent_timeout", "")
    assert api.update_controller_options(first, "gpu", 0)
    assert api.update_controller_options(first, "agent_timeout", "30")
    assert api.update_controller_selection(api.binding, "Android #2")
    assert api.get_options()["Android #2"]["address"] == ""
    assert not api.update_controller_field(first, "address", "late")
    assert api.update_controller_selection(api.binding, "Android #1")
    assert api.flush(c.tasks.target)
    assert api.get_options()["Android #1"]["address"] == "draft"


def test_revisiting_controller_rejects_old_queued_device_result(editor):
    c, _, _ = editor
    c._task_service.interface["controller"].extend(controllers())
    api = c.options
    assert api.select_task(c.tasks.target, _CONTROLLER_)
    assert api.update_controller_selection(api.binding, "Android #1")
    first = api.binding
    assert api.update_controller_selection(first, "Android #2")
    assert api.update_controller_selection(api.binding, "Android #1")
    assert not api.update_controller_device(first, "Stale", {"address": "stale"})
    assert api.get_options()["Android #1"]["address"] == ""
    assert api.update_controller_device(
        api.binding, "Device", {"address": "kept", "emulator_path": "not used"}
    )
    assert api.get_options()["Android #1"]["address"] == "kept"
    assert api.get_options()["Android #1"]["emulator_path"] == ""
