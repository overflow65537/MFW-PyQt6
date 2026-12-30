"""PI v2.12 Custom 控制器的单元测试。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QVBoxLayout

from app.common.constants import _CONTROLLER_
from app.core.item import TaskItem
from app.desktop.signals import EditorSignals
from app.core.runner.maafw import MaaFW
import asyncio
from app.core.device.connection import Connector
from app.core.device.targets import library_path
from app.core.model import CoreError
from app.core.plan import DeviceSpec
from app.desktop.option_service import OptionService
from app.view.task_interface.components.option_widget_mixin.controller_setting_mixin import (
    ControllerSettingWidget,
)

CUSTOM = "SerialDevice"
ANDROID = "Android"


def _interface(library: str = "controllers/device.dll", config: dict | None = None):
    custom: dict = {"library": library}
    if config is not None:
        custom["config"] = config
    return {
        "controller": [
            {"name": ANDROID, "type": "Adb", "label": ANDROID},
            {"name": CUSTOM, "type": "Custom", "label": CUSTOM, "custom": custom},
        ],
        "resource": [],
        "task": [],
        "option": {},
    }


class CustomLibraryPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.base = Path(self.temp_dir.name)

    def test_relative_path_resolves_against_interface_dir(self):
        resolved = library_path(self.base, "controllers/device.dll")
        self.assertEqual((self.base / "controllers" / "device.dll").resolve(), resolved)

    def test_project_dir_placeholder_is_supported(self):
        resolved = library_path(self.base, "{PROJECT_DIR}/controllers/device.so")
        self.assertEqual((self.base / "controllers" / "device.so").resolve(), resolved)

    def test_absolute_path_is_kept(self):
        absolute = (self.base / "plugin" / "device.dll").resolve()
        self.assertEqual(absolute, library_path(self.base, str(absolute)))

    def test_path_depends_only_on_selected_bundle(self):
        other = self.base / "bundle"
        other.mkdir()
        resolved = library_path(other, "controllers/device.dll")
        self.assertEqual((other / "controllers" / "device.dll").resolve(), resolved)


class CustomControllerConnectTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.base = Path(self.temp_dir.name)

    async def _connect(self, interface, trusted=True, error=None):
        spec = DeviceSpec(
            self.base,
            interface["controller"][1],
            {CUSTOM: {"trust_custom_controller": trusted}},
            {"name": "R"},
        )
        self.maafw = Mock()
        self.maafw.connect_custom_controller.side_effect = error
        self.events = []
        connector = Connector(
            spec, self.maafw, lambda kind, **data: self.events.append((kind, data))
        )
        self.addCleanup(connector.close)
        await connector.connect(asyncio.Event())

    async def test_connect_device_dispatches_custom_when_trusted(self):
        await self._connect(_interface(config={"port": "COM3"}))
        self.maafw.connect_custom_controller.assert_called_once_with(
            str((self.base / "controllers" / "device.dll").resolve()), {"port": "COM3"}
        )

    async def test_untrusted_custom_controller_is_rejected(self):
        with self.assertRaises(CoreError):
            await self._connect(_interface(), False)
        self.maafw.connect_custom_controller.assert_not_called()
        self.assertEqual("custom_controller_not_trusted", self.events[-1][1]["reason"])

    async def test_empty_library_is_rejected(self):
        with self.assertRaises(CoreError):
            await self._connect(_interface(library=""))
        self.maafw.connect_custom_controller.assert_not_called()
        self.assertEqual("custom_library_empty", self.events[-1][1]["reason"])

    async def test_loader_error_is_reported_without_exposing_library_parameters(self):
        with self.assertRaises(CoreError) as exc:
            await self._connect(_interface(), error=RuntimeError("secret"))
        self.assertEqual("DEVICE_CONNECTION_FAILED", exc.exception.code)
        self.assertNotIn("secret", str(exc.exception))

    async def test_import_error_means_unsupported_maa(self):
        with self.assertRaises(CoreError) as exc:
            await self._connect(_interface(), error=ImportError("missing"))
        self.assertEqual("UNSUPPORTED_CONTROLLER", exc.exception.code)

    async def test_non_object_config_falls_back_to_empty_dict(self):
        await self._connect(_interface(config=["not", "object"]))
        self.assertEqual({}, self.maafw.connect_custom_controller.call_args.args[1])


class MaaFWCustomControllerTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    async def test_connect_custom_controller_uses_from_library(self):
        fw = MaaFW()
        fake_controller = object()
        fake_cls = Mock()
        fake_cls.from_library = Mock(return_value=fake_controller)
        with (
            patch("app.core.runner.maafw.CustomController", fake_cls),
            patch.object(
                fw, "_connect_controller", return_value=True
            ) as connect_controller,
        ):
            ok = fw.connect_custom_controller("C:/x/device.dll", {"port": "COM3"})

        self.assertTrue(ok)
        fake_cls.from_library.assert_called_once_with(
            "C:/x/device.dll", {"port": "COM3"}
        )
        connect_controller.assert_called_once()
        self.assertIs(fake_controller, connect_controller.call_args.args[0])

    async def test_connect_custom_controller_unsupported_raises(self):
        fw = MaaFW()
        with patch("app.core.runner.maafw.CustomController", None):
            with self.assertRaises(RuntimeError):
                fw.connect_custom_controller("C:/x/device.dll", {})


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


class CustomControllerSettingUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _build_widget(self):
        interface = _interface(config={"port": "COM3"})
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

    def test_custom_controller_is_selectable_and_trust_defaults_false(self):
        widget, task = self._build_widget()

        self._select(widget, CUSTOM)

        self.assertEqual("custom", widget.current_controller_type)
        self.assertFalse(task.task_option[CUSTOM].get("trust_custom_controller"))
        switch = widget.resource_setting_widgets["trust_custom_controller"]
        self.assertFalse(switch.isChecked())
        self.assertFalse(switch.isHidden())
        self.assertFalse(widget.resource_setting_widgets["search_combo"].isVisible())

    def test_trust_switch_persists_to_controller_options(self):
        widget, task = self._build_widget()
        self._select(widget, CUSTOM)
        switch = widget.resource_setting_widgets["trust_custom_controller"]

        switch.setChecked(True)
        self.app.processEvents()

        self.assertTrue(task.task_option[CUSTOM].get("trust_custom_controller"))


if __name__ == "__main__":
    unittest.main()
