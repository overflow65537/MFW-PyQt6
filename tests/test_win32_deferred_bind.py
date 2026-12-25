"""MaaFw 6.0 Win32 延迟绑定（BindTarget）的单元测试。"""

from __future__ import annotations

import copy
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QVBoxLayout

from app.common.constants import _CONTROLLER_
from app.core.item import CoreSignalBus, RunnerEvents, TaskItem
from app.core.runner.task_flow import TaskFlowRunner
from app.core.service.i18n_service import I18nService
from app.core.service.option_service import OptionService
from app.core.utils.win32_methods import (
    resolve_win32_input_method,
    resolve_win32_screencap_method,
)
from app.view.task_interface.components.option_widget_mixin.controller_setting_mixin import (
    ControllerSettingWidget,
)

WIN32 = "Win32-Window"
ANDROID = "Android"
WIN32_BLOCK = {
    "screencap": "Background",
    "mouse": "SendMessage",
    "keyboard": "SendMessage",
}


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


def _interface():
    return {
        "controller": [
            {"name": ANDROID, "type": "Adb", "label": ANDROID},
            {
                "name": WIN32,
                "type": "Win32",
                "label": WIN32,
                "win32": dict(WIN32_BLOCK),
            },
        ],
        "resource": [],
        "task": [],
        "option": {},
    }


def _make_runner():
    config_service = SimpleNamespace(
        current_config_id="config-a",
        get_config=Mock(return_value=None),
        get_bundle_path_for_config=Mock(return_value="./"),
    )
    maafw = SimpleNamespace(
        callback=_Signal(),
        custom_info=_Signal(),
        agent_info=_Signal(),
        resource=object(),
        controller=object(),
        connect_win32hwnd=AsyncMock(return_value=True),
    )
    runner = TaskFlowRunner(
        task_service=_FakeTaskService(_interface()),
        config_service=config_service,
        runner_events=RunnerEvents(),
        config_id="config-a",
        maafw=maafw,
    )
    runner._auto_find_win32_window = AsyncMock(return_value=None)
    runner._start_process = Mock(return_value=object())
    return runner, maafw


def _expected_methods():
    return (
        resolve_win32_screencap_method(None, fallback=WIN32_BLOCK["screencap"]),
        resolve_win32_input_method(None, fallback=WIN32_BLOCK["mouse"]),
        resolve_win32_input_method(None, fallback=WIN32_BLOCK["keyboard"]),
    )


class Win32DeferredBindConnectTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.runner, self.maafw = _make_runner()

    def _raw(self, **options):
        return {"controller_type": WIN32, WIN32: dict(options)}

    async def test_deferred_bind_starts_program_and_connects_with_none(self):
        raw = self._raw(
            win32_deferred_bind=True,
            program_path="C:/Games/Example.exe",
            program_params="--fullscreen",
        )

        ok = await self.runner._connect_win32_controller(raw)

        self.assertTrue(ok)
        self.runner._auto_find_win32_window.assert_not_awaited()
        self.runner._start_process.assert_called_once_with(
            "C:/Games/Example.exe", "--fullscreen"
        )
        screencap, mouse, keyboard = _expected_methods()
        self.maafw.connect_win32hwnd.assert_awaited_once_with(
            None, screencap, mouse, keyboard
        )

    async def test_deferred_bind_without_program_path_connects_with_none(self):
        raw = self._raw(win32_deferred_bind=True)

        ok = await self.runner._connect_win32_controller(raw)

        self.assertTrue(ok)
        self.runner._start_process.assert_not_called()
        self.runner._auto_find_win32_window.assert_not_awaited()
        screencap, mouse, keyboard = _expected_methods()
        self.maafw.connect_win32hwnd.assert_awaited_once_with(
            None, screencap, mouse, keyboard
        )

    async def test_deferred_bind_returns_false_when_connection_fails(self):
        self.maafw.connect_win32hwnd = AsyncMock(return_value=False)
        raw = self._raw(win32_deferred_bind=True)

        ok = await self.runner._connect_win32_controller(raw)

        self.assertFalse(ok)

    async def test_disabled_keeps_found_window_behavior(self):
        self.runner._auto_find_win32_window = AsyncMock(
            return_value={"hwnd": "12345", "device_name": "Example(12345)"}
        )
        raw = self._raw(
            hwnd="999",
            program_path="C:/Games/Example.exe",
        )

        ok = await self.runner._connect_win32_controller(raw)

        self.assertTrue(ok)
        self.runner._auto_find_win32_window.assert_awaited_once()
        self.runner._start_process.assert_not_called()
        screencap, mouse, keyboard = _expected_methods()
        self.maafw.connect_win32hwnd.assert_awaited_once_with(
            12345, screencap, mouse, keyboard
        )

    async def test_disabled_without_window_or_program_still_reports_error(self):
        hints: list[dict] = []
        self.runner.runner_events.controller_setup_hint_requested.connect(hints.append)
        raw = self._raw()

        ok = await self.runner._connect_win32_controller(raw)

        self.assertFalse(ok)
        self.runner._auto_find_win32_window.assert_awaited_once()
        self.maafw.connect_win32hwnd.assert_not_awaited()
        self.assertEqual("win32_program_path_empty", hints[-1]["reason"])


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


class Win32DeferredBindUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _build_widget(self):
        interface = _interface()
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

    def test_switch_defaults_false_visible_and_persists(self):
        widget, task = self._build_widget()
        self._select(widget, WIN32)

        switch = widget.resource_setting_widgets["win32_deferred_bind"]
        self.assertFalse(task.task_option[WIN32].get("win32_deferred_bind"))
        self.assertFalse(switch.isChecked())
        self.assertFalse(switch.isHidden())
        self.assertFalse(
            widget.resource_setting_widgets["win32_deferred_bind_label"].isHidden()
        )

        switch.setChecked(True)
        self.app.processEvents()
        self.assertTrue(task.task_option[WIN32].get("win32_deferred_bind"))

        # 切走再切回，应按已保存配置回填开关状态
        self._select(widget, ANDROID)
        self._select(widget, WIN32)
        self.assertTrue(switch.isChecked())


if __name__ == "__main__":
    unittest.main()
