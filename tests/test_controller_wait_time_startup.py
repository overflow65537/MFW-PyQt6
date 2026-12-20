from __future__ import annotations

import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QVBoxLayout

from app.common.constants import _CONTROLLER_
from app.core.item import CoreSignalBus, RunnerEvents, TaskItem
from app.core.runner.task_flow import TaskFlowRunner
from app.core.service.i18n_service import I18nService
from app.core.service.option_service import OptionService
from app.view.task_interface.components.option_widget_mixin.controller_setting_mixin import (
    ControllerSettingWidget,
)

WIN32 = "Win32-Window"
ANDROID = "Android"


class _Signal:
    def __init__(self):
        self.connect = Mock()


class _FakeTaskService:
    def __init__(self, task: TaskItem, interface: dict):
        self.task = task
        self.interface = interface
        self.updates = 0

    def get_task(self, task_id: str):
        return self.task if task_id == _CONTROLLER_ else None

    def update_task(self, task: TaskItem) -> bool:
        self.updates += 1
        return True

    def refresh_hidden_flags(self) -> None:
        pass

    def get_current_speedrun_config(self):
        return {}

    def build_speedrun_config(self, name, existing):
        return existing or {}


class ControllerWaitTimePersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _build_widget(self, task_option: dict):
        interface = {
            "controller": [
                {"name": ANDROID, "type": "Adb", "label": ANDROID, "description": ""},
                {
                    "name": WIN32,
                    "type": "Win32",
                    "label": WIN32,
                    "description": "",
                    "permission_required": True,
                    "win32": {
                        "class_regex": "UnityWndClass",
                        "window_regex": "^(战双帕弥什)$",
                        "screencap": "Background",
                        "mouse": "SendMessageWithCursorPos",
                        "keyboard": "SendMessageWithCursorPos",
                    },
                },
            ],
            "option": {},
            "resource": [],
        }
        task = TaskItem(
            name="Controller",
            item_id=_CONTROLLER_,
            is_checked=True,
            task_option=task_option,
        )
        task_service = _FakeTaskService(task, interface)
        service = OptionService(task_service, CoreSignalBus())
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

    def _select_controller(self, widget: ControllerSettingWidget, name: str):
        combo = widget.resource_setting_widgets["ctrl_combo"]
        for index in range(combo.count()):
            if combo.itemText(index) == name:
                combo.setCurrentIndex(index)
                self.app.processEvents()
                return
        self.fail(f"controller {name!r} not found in combo")

    def test_switching_to_win32_persists_default_wait_time(self):
        """从 Android 切到 Win32 后，界面显示的 30 秒必须真正落盘。"""
        widget, task = self._build_widget({"controller_type": ANDROID})

        self._select_controller(widget, WIN32)

        stored = task.task_option[WIN32]
        edit = widget.resource_setting_widgets["win32_wait_time"]
        self.assertEqual("30", edit.text())
        self.assertEqual(30, stored.get("wait_time"))
        # 接口声明的鼠标/键盘/截图默认值也应随切换写入，而不是被隐藏控件带偏。
        self.assertEqual(32, stored.get("mouse_input_methods"))
        self.assertEqual(32, stored.get("keyboard_input_methods"))

    def test_editing_other_win32_fields_does_not_reset_wait_time(self):
        """切换后编辑程序路径等字段，不应把已保存的等待时间覆盖回 0。"""
        widget, task = self._build_widget({"controller_type": ANDROID})
        self._select_controller(widget, WIN32)

        program_path = widget.resource_setting_widgets["program_path"]
        program_path.setText(
            "D:/Punishing Gray Raven bilibili/Punishing Gray Raven Game/PGR.exe"
        )
        self.app.processEvents()

        self.assertEqual(30, task.task_option[WIN32].get("wait_time"))
        self.assertEqual(
            "30", widget.resource_setting_widgets["win32_wait_time"].text()
        )

    def test_user_retains_explicit_wait_time_and_can_change_it(self):
        """已有配置的等待时间不能被回填覆盖；用户仍可正常改成其它值。"""
        widget, task = self._build_widget(
            {
                "controller_type": WIN32,
                ANDROID: {},
                WIN32: {
                    "permission_required": True,
                    "wait_time": 0,
                    "program_path": "",
                },
            }
        )
        self.assertEqual(0, task.task_option[WIN32].get("wait_time"))

        edit = widget.resource_setting_widgets["win32_wait_time"]
        edit.selectAll()
        QTest.keyClicks(edit, "45")
        self.app.processEvents()

        self.assertEqual("45", edit.text())
        self.assertEqual(45, task.task_option[WIN32].get("wait_time"))

        self._select_controller(widget, ANDROID)
        self._select_controller(widget, WIN32)
        self.assertEqual("45", edit.text())
        self.assertEqual(45, task.task_option[WIN32].get("wait_time"))


class PollConnectStartupDelayTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        source_i18n = I18nService(language="zh_cn")
        task_service = SimpleNamespace(
            interface={},
            builtin_task_loader=SimpleNamespace(i18n_service=source_i18n),
            get_tasks=Mock(return_value=[]),
            update_task=Mock(return_value=True),
        )
        maafw = SimpleNamespace(
            callback=_Signal(),
            custom_info=_Signal(),
            agent_info=_Signal(),
        )
        self.runner = TaskFlowRunner(
            task_service=task_service,
            config_service=SimpleNamespace(),
            runner_events=RunnerEvents(),
            maafw=maafw,
        )
        self.logs: list[tuple[str, str]] = []
        self.runner.log_output.connect(lambda level, text: self.logs.append((level, text)))

    async def test_first_attempt_happens_after_initial_startup_grace(self):
        started = time.monotonic()
        attempt_times: list[float] = []

        async def connect():
            attempt_times.append(time.monotonic() - started)
            return True

        ok = await self.runner._poll_connect(
            2, "waiting for program start...", connect, retry_interval=3
        )

        self.assertTrue(ok)
        self.assertEqual(1, len(attempt_times))
        self.assertGreaterEqual(attempt_times[0], 1.8)
        self.assertTrue(
            any("waiting for program start...2 seconds" in text for _, text in self.logs)
        )

    async def test_failed_attempt_after_grace_is_retried_until_success(self):
        started = time.monotonic()
        attempt_times: list[float] = []

        async def connect():
            attempt_times.append(time.monotonic() - started)
            return len(attempt_times) >= 2

        ok = await self.runner._poll_connect(
            3, "waiting for program start...", connect, retry_interval=1
        )

        self.assertTrue(ok)
        self.assertEqual(2, len(attempt_times))
        self.assertGreaterEqual(attempt_times[0], 0.9)
        self.assertGreaterEqual(attempt_times[1], 1.9)


if __name__ == "__main__":
    unittest.main()
