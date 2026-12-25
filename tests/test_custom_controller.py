"""PI v2.12 Custom 控制器的单元测试。"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QVBoxLayout

from app.common.constants import _CONTROLLER_
from app.core.item import CoreSignalBus, RunnerEvents, TaskItem
from app.core.runner.maafw import MaaFW
from app.core.runner.task_flow import TaskFlowRunner
from app.core.service.i18n_service import I18nService
from app.core.service.option_service import OptionService
from app.view.task_interface.components.option_widget_mixin.controller_setting_mixin import (
    ControllerSettingWidget,
)

CUSTOM = "SerialDevice"
ANDROID = "Android"


class _Signal:
    def __init__(self):
        self.connect = Mock()


class _FakeTaskService:
    def __init__(self, interface: dict):
        self.interface = copy.deepcopy(interface)
        self.builtin_task_loader = SimpleNamespace(
            i18n_service=I18nService(language="zh_cn")
        )
        self.get_tasks = Mock(return_value=[])
        self.update_task = Mock(return_value=True)
        self.refresh_hidden_flags = Mock()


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


def _make_runner(interface: dict, bundle_path: str):
    config_service = SimpleNamespace(
        current_config_id="config-a",
        get_config=Mock(return_value=None),
        get_bundle_path_for_config=Mock(return_value=bundle_path),
    )
    maafw = SimpleNamespace(
        callback=_Signal(),
        custom_info=_Signal(),
        agent_info=_Signal(),
        resource=object(),
        controller=object(),
        connect_custom_controller=AsyncMock(return_value=True),
    )
    runner = TaskFlowRunner(
        task_service=_FakeTaskService(interface),
        config_service=config_service,
        runner_events=RunnerEvents(),
        config_id="config-a",
        maafw=maafw,
    )
    # 运行时由 _prepare_runtime_snapshot 从 config_service 写入 bundle_path
    runner.bundle_path = bundle_path
    return runner, maafw


class CustomLibraryPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.base = Path(self.temp_dir.name)

    def test_relative_path_resolves_against_interface_dir(self):
        runner, _ = _make_runner(_interface(), str(self.base))
        resolved = runner._resolve_custom_library_path("controllers/device.dll")
        self.assertEqual(
            (self.base / "controllers" / "device.dll").resolve(), resolved
        )

    def test_project_dir_placeholder_is_supported(self):
        runner, _ = _make_runner(_interface(), str(self.base))
        resolved = runner._resolve_custom_library_path(
            "{PROJECT_DIR}/controllers/device.so"
        )
        self.assertEqual(
            (self.base / "controllers" / "device.so").resolve(), resolved
        )

    def test_absolute_path_is_kept(self):
        absolute = (self.base / "plugin" / "device.dll").resolve()
        runner, _ = _make_runner(_interface(), str(self.base))
        self.assertEqual(absolute, runner._resolve_custom_library_path(str(absolute)))

    def test_interface_manager_dir_takes_priority(self):
        other = self.base / "bundle"
        other.mkdir()
        runner, _ = _make_runner(_interface(), str(self.base))
        runner._runtime_interface_manager = SimpleNamespace(_interface_dir=other)
        resolved = runner._resolve_custom_library_path("controllers/device.dll")
        self.assertEqual((other / "controllers" / "device.dll").resolve(), resolved)


class CustomControllerConnectTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.base = Path(self.temp_dir.name)

    async def test_connect_device_dispatches_custom_when_trusted(self):
        runner, maafw = _make_runner(
            _interface(config={"port": "COM3"}), str(self.base)
        )
        statuses: list[dict] = []
        runner.runner_events.start_button_status.connect(statuses.append)
        raw = {
            "controller_type": CUSTOM,
            CUSTOM: {"trust_custom_controller": True},
        }

        ok = await runner.connect_device(raw)

        self.assertTrue(ok)
        expected_path = str((self.base / "controllers" / "device.dll").resolve())
        maafw.connect_custom_controller.assert_awaited_once_with(
            expected_path, {"port": "COM3"}
        )
        self.assertTrue(any(item.get("device_ready") for item in statuses))

    async def test_untrusted_custom_controller_is_rejected(self):
        runner, maafw = _make_runner(_interface(), str(self.base))
        hints: list[dict] = []
        runner.runner_events.controller_setup_hint_requested.connect(hints.append)
        raw = {"controller_type": CUSTOM, CUSTOM: {}}

        ok = await runner._connect_custom_controller(raw)

        self.assertFalse(ok)
        maafw.connect_custom_controller.assert_not_awaited()
        self.assertEqual("custom_controller_not_trusted", hints[-1]["reason"])

    async def test_empty_library_is_rejected(self):
        runner, maafw = _make_runner(_interface(library=""), str(self.base))
        hints: list[dict] = []
        runner.runner_events.controller_setup_hint_requested.connect(hints.append)
        raw = {
            "controller_type": CUSTOM,
            CUSTOM: {"trust_custom_controller": True},
        }

        ok = await runner._connect_custom_controller(raw)

        self.assertFalse(ok)
        maafw.connect_custom_controller.assert_not_awaited()
        self.assertEqual("custom_library_empty", hints[-1]["reason"])

    async def test_runtime_error_from_loader_returns_false(self):
        runner, maafw = _make_runner(_interface(), str(self.base))
        maafw.connect_custom_controller = AsyncMock(
            side_effect=RuntimeError("Failed to create custom controller from library")
        )
        logs: list[tuple[str, str]] = []
        runner.log_output.connect(lambda level, text: logs.append((level, text)))
        raw = {
            "controller_type": CUSTOM,
            CUSTOM: {"trust_custom_controller": True},
        }

        ok = await runner._connect_custom_controller(raw)

        self.assertFalse(ok)
        self.assertTrue(any(level == "ERROR" for level, _ in logs))

    async def test_import_error_means_unsupported_maa(self):
        runner, maafw = _make_runner(_interface(), str(self.base))
        maafw.connect_custom_controller = AsyncMock(side_effect=ImportError("missing"))
        logs: list[tuple[str, str]] = []
        runner.log_output.connect(lambda level, text: logs.append((level, text)))
        raw = {
            "controller_type": CUSTOM,
            CUSTOM: {"trust_custom_controller": True},
        }

        ok = await runner._connect_custom_controller(raw)

        self.assertFalse(ok)
        self.assertTrue(any("CustomController" in text for _, text in logs))

    async def test_non_object_config_falls_back_to_empty_dict(self):
        runner, maafw = _make_runner(
            _interface(config=["not", "object"]), str(self.base)
        )
        raw = {
            "controller_type": CUSTOM,
            CUSTOM: {"trust_custom_controller": True},
        }

        ok = await runner._connect_custom_controller(raw)

        self.assertTrue(ok)
        self.assertEqual({}, maafw.connect_custom_controller.await_args.args[1])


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
            ok = await fw.connect_custom_controller("C:/x/device.dll", {"port": "COM3"})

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
                await fw.connect_custom_controller("C:/x/device.dll", {})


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
        service = OptionService(_UiTaskService(task, interface), CoreSignalBus())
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
