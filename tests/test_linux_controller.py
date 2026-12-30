"""MaaFw 6.0 Linux 控制器（PI type: Linux）的单元测试。"""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QVBoxLayout

from app.common.constants import _CONTROLLER_
from app.core.item import TaskItem
from app.desktop.signals import EditorSignals
from app.core.runner.maafw import MaaFW
import asyncio
from pathlib import Path
from app.core.device.connection import Connector
from app.core.model import CoreError
from app.core.plan import DeviceSpec
from app.desktop.option_service import OptionService
from app.view.task_interface.components.option_widget_mixin.controller_setting_mixin import (
    ControllerSettingWidget,
)

LINUX = "LinuxWayland"
ANDROID = "Android"


def _interface(linux: dict | None = None):
    return {
        "controller": [
            {"name": ANDROID, "type": "Adb", "label": ANDROID},
            {
                "name": LINUX,
                "type": "Linux",
                "label": LINUX,
                "linux": linux if linux is not None else {},
            },
        ],
        "resource": [],
        "task": [],
        "option": {},
    }


class LinuxControllerConnectTests(unittest.IsolatedAsyncioTestCase):
    async def _connect(
        self, linux, controller_options=None, *, platform="linux", error=None
    ):
        maafw = Mock()
        maafw.connect_linux.side_effect = error
        hints = []
        spec = DeviceSpec(
            Path.cwd(),
            _interface(linux)["controller"][1],
            {LINUX: controller_options or {}},
            {"name": "R"},
        )
        connector = Connector(spec, maafw, lambda kind, **data: hints.append(data))
        self.addCleanup(connector.close)
        with patch("app.core.device.connection.sys.platform", platform):
            try:
                await connector.connect(asyncio.Event())
                return True, maafw, hints
            except CoreError as exc:
                self.assertIn(
                    exc.code,
                    (
                        "DEVICE_SETUP",
                        "UNSUPPORTED_PLATFORM",
                        "DEVICE_CONNECTION_FAILED",
                    ),
                )
                return False, maafw, hints

    async def test_extimage_config_built_from_interface(self):
        ok, maafw, _ = await self._connect(
            {
                "screencap": "ExtImage",
                "input": "uinput",
                "wlr_socket_path": "/run/user/1000/wayland-0",
                "use_win32_vk_code": True,
            }
        )

        self.assertTrue(ok)
        maafw.connect_linux.assert_called_once_with(
            {
                "screencap_method": 2,
                "input_method": 2,
                "use_win32_vk_code": True,
                "wlr_socket_path": "/run/user/1000/wayland-0",
            }
        )

    async def test_options_override_interface_values(self):
        ok, maafw, _ = await self._connect(
            {
                "screencap": "Weston",
                "input": "Libei",
                "wlr_socket_path": "/iface/wayland-0",
                "weston_socket_path": "/iface/weston-0",
                "use_win32_vk_code": True,
            },
            {
                "weston_socket_path": "/custom/weston-1",
                "use_win32_vk_code": False,
            },
        )

        self.assertTrue(ok)
        maafw.connect_linux.assert_called_once_with(
            {
                "screencap_method": 8,
                "input_method": 4,
                "use_win32_vk_code": False,
                "wlr_socket_path": "/iface/wayland-0",
                "weston_socket_path": "/custom/weston-1",
            }
        )

    async def test_method_names_are_case_insensitive(self):
        ok, maafw, _ = await self._connect(
            {
                "screencap": "extimage",
                "input": "WLR",
                "wlr_socket_path": "/run/user/1000/wayland-0",
            }
        )

        self.assertTrue(ok)
        config = maafw.connect_linux.call_args.args[0]
        self.assertEqual(2, config["screencap_method"])
        self.assertEqual(1, config["input_method"])

    async def test_defaults_when_unspecified(self):
        ok, maafw, _ = await self._connect({})

        self.assertTrue(ok)
        maafw.connect_linux.assert_called_once_with(
            {
                "screencap_method": 4,
                "input_method": 4,
                "use_win32_vk_code": False,
            }
        )

    async def test_unknown_screencap_is_rejected(self):
        ok, maafw, hints = await self._connect({"screencap": "Bogus"})

        self.assertFalse(ok)
        maafw.connect_linux.assert_not_called()
        self.assertEqual("linux_screencap_invalid", hints[-1]["reason"])

    async def test_unknown_input_is_rejected(self):
        ok, maafw, hints = await self._connect(
            {
                "screencap": "PipeWire",
                "input": "Gamepad",
                "wlr_socket_path": "/run/user/1000/wayland-0",
            }
        )

        self.assertFalse(ok)
        maafw.connect_linux.assert_not_called()
        self.assertEqual("linux_input_invalid", hints[-1]["reason"])

    async def test_extimage_requires_wlr_socket(self):
        ok, maafw, hints = await self._connect({"screencap": "ExtImage"})

        self.assertFalse(ok)
        maafw.connect_linux.assert_not_called()
        self.assertEqual("linux_wlr_socket_empty", hints[-1]["reason"])

    async def test_wlr_input_requires_wlr_socket(self):
        ok, maafw, hints = await self._connect(
            {"screencap": "PipeWire", "input": "Wlr"}
        )

        self.assertFalse(ok)
        maafw.connect_linux.assert_not_called()
        self.assertEqual("linux_wlr_socket_empty", hints[-1]["reason"])

    async def test_weston_requires_weston_socket(self):
        ok, maafw, hints = await self._connect(
            {"screencap": "Weston", "input": "Libei"}
        )

        self.assertFalse(ok)
        maafw.connect_linux.assert_not_called()
        self.assertEqual("linux_weston_socket_empty", hints[-1]["reason"])

    async def test_non_linux_platform_is_rejected(self):
        ok, maafw, _ = await self._connect({}, platform="win32")
        self.assertFalse(ok)
        maafw.connect_linux.assert_not_called()

    async def test_connect_device_dispatches_linux(self):
        ok, maafw, _ = await self._connect({"screencap": "PipeWire", "input": "Libei"})
        self.assertTrue(ok)
        self.assertEqual(
            {
                "screencap_method": 4,
                "input_method": 4,
                "use_win32_vk_code": False,
            },
            maafw.connect_linux.call_args.args[0],
        )

    async def test_creation_runtime_error_returns_false(self):
        ok, _, _ = await self._connect({}, error=RuntimeError("failed"))
        self.assertFalse(ok)


class MaaFWLinuxControllerTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    async def test_connect_linux_uses_linux_controller(self):
        fw = MaaFW()
        fake_controller = object()
        fake_cls = Mock(return_value=fake_controller)
        config = {"screencap_method": 2, "input_method": 2}
        with (
            patch("app.core.runner.maafw.LinuxController", fake_cls),
            patch.object(
                fw, "_connect_controller", return_value=True
            ) as connect_controller,
        ):
            ok = fw.connect_linux(config)

        self.assertTrue(ok)
        fake_cls.assert_called_once_with(config)
        connect_controller.assert_called_once()
        self.assertIs(fake_controller, connect_controller.call_args.args[0])

    async def test_connect_linux_unsupported_raises(self):
        fw = MaaFW()
        with patch("app.core.runner.maafw.LinuxController", None):
            with self.assertRaises(RuntimeError):
                fw.connect_linux({})


class _UiTaskService:
    def __init__(self, task: TaskItem, interface: dict):
        self.task = task
        self.interface = interface

    def get_task(self, task_id: str):
        return self.task if task_id == _CONTROLLER_ else None

    def update_task(self, task: TaskItem) -> bool:
        return True

    def refresh_hidden_flags(self) -> None:
        pass

    def get_current_speedrun_config(self):
        return {}

    def build_speedrun_config(self, name, existing):
        return existing or {}


class LinuxControllerSettingUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _build_widget(self, platform: str = "linux"):
        interface = _interface(
            {
                "screencap": "ExtImage",
                "input": "UInput",
                "wlr_socket_path": "/run/user/1000/wayland-0",
                "use_win32_vk_code": True,
            }
        )
        task = TaskItem(
            name="Controller",
            item_id=_CONTROLLER_,
            is_checked=True,
            task_option={"controller_type": ANDROID},
        )
        service = OptionService(_UiTaskService(task, interface), EditorSignals())
        service.select_task(_CONTROLLER_)
        coordinator = SimpleNamespace(
            interface_api=SimpleNamespace(data=interface),
            options=service,
        )
        with patch("sys.platform", platform):
            widget = ControllerSettingWidget(coordinator, QVBoxLayout())
            widget._toggle_description = lambda visible: None
            widget._set_description = lambda text, has_options=False: None
            widget.create_settings()
            self.app.processEvents()
        return widget, task

    def _select(self, widget: ControllerSettingWidget, name: str):
        combo = widget.resource_setting_widgets["ctrl_combo"]
        for index in range(combo.count()):
            if combo.itemText(index) == name:
                combo.setCurrentIndex(index)
                self.app.processEvents()
                return
        self.fail(f"controller {name!r} not found in combo")

    def test_linux_controller_selectable_with_interface_defaults(self):
        widget, task = self._build_widget()
        self._select(widget, LINUX)

        self.assertEqual("linux", widget.current_controller_type)
        stored = task.task_option[LINUX]
        self.assertEqual("/run/user/1000/wayland-0", stored.get("wlr_socket_path"))
        self.assertEqual("", stored.get("weston_socket_path"))
        self.assertTrue(stored.get("use_win32_vk_code"))
        self.assertEqual(
            "/run/user/1000/wayland-0",
            widget.resource_setting_widgets["linux_wlr_socket_path"].text(),
        )
        self.assertTrue(
            widget.resource_setting_widgets["use_win32_vk_code"].isChecked()
        )
        self.assertFalse(
            widget.resource_setting_widgets["linux_wlr_socket_path"].isHidden()
        )

    def test_linux_options_persist_with_aliases(self):
        widget, task = self._build_widget()
        self._select(widget, LINUX)

        wlr_edit = widget.resource_setting_widgets["linux_wlr_socket_path"]
        wlr_edit.setText("/custom/wayland-9")
        self.app.processEvents()
        weston_edit = widget.resource_setting_widgets["linux_weston_socket_path"]
        weston_edit.setText("/custom/weston-0")
        self.app.processEvents()
        vk_switch = widget.resource_setting_widgets["use_win32_vk_code"]
        vk_switch.setChecked(False)
        self.app.processEvents()

        stored = task.task_option[LINUX]
        self.assertEqual("/custom/wayland-9", stored.get("wlr_socket_path"))
        self.assertEqual("/custom/weston-0", stored.get("weston_socket_path"))
        self.assertFalse(stored.get("use_win32_vk_code"))
        self.assertNotIn("linux_wlr_socket_path", stored)
        self.assertNotIn("linux_weston_socket_path", stored)

    def test_linux_controller_hidden_on_other_platforms(self):
        widget, _ = self._build_widget(platform="win32")
        combo = widget.resource_setting_widgets["ctrl_combo"]
        labels = [combo.itemText(i) for i in range(combo.count())]
        self.assertNotIn(LINUX, labels)


if __name__ == "__main__":
    unittest.main()
