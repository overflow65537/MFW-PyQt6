from __future__ import annotations

import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtWidgets import QApplication

from app.core.item import RunnerEvents
from app.core.runner.task_flow import TaskFlowRunner
from app.core.service.i18n_service import I18nService
from app.view.main_window.main_window import MainWindow


class _Signal:
    def __init__(self):
        self.connect = Mock()


class _FakeWindow:
    def tr(self, text: str) -> str:
        return text


class ControllerSetupHintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        interface = {
            "controller": [
                {"name": "adb", "label": "Android 设备", "type": "adb"},
                {"name": "Win32Controller", "label": "", "type": "win32"},
                {"name": "WhitespaceLabel", "label": "   ", "type": "win32"},
                {"name": "NameOnly", "type": "win32"},
            ],
            "resource": [
                {
                    "name": "Filtered",
                    "controller": ["Win32Controller", "adb"],
                },
                {"name": "StringAllowed", "controller": "adb"},
                {"name": "All"},
            ],
        }
        source_i18n = I18nService(language="zh_cn")
        task_service = SimpleNamespace(
            interface=deepcopy(interface),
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
        self.runner._runtime_interface = deepcopy(interface)

    def test_resource_supported_controllers_prefer_label_and_fallback_to_name(self):
        self.assertEqual(
            ["Win32Controller", "Android 设备"],
            self.runner._get_resource_supported_controller_names("Filtered"),
        )

    def test_string_controller_constraint_uses_display_label(self):
        self.assertEqual(
            ["Android 设备"],
            self.runner._get_resource_supported_controller_names("StringAllowed"),
        )

    def test_unconstrained_resource_lists_all_display_names(self):
        self.assertEqual(
            ["Android 设备", "Win32Controller", "WhitespaceLabel", "NameOnly"],
            self.runner._get_resource_supported_controller_names("All"),
        )

    def test_unknown_controller_constraint_falls_back_to_raw_name(self):
        self.runner._runtime_interface["resource"].append(
            {"name": "Unknown", "controller": ["missing"]}
        )
        self.assertEqual(
            ["missing"],
            self.runner._get_resource_supported_controller_names("Unknown"),
        )

    def test_setup_hint_payload_contains_display_names(self):
        payloads: list[dict] = []
        self.runner.runner_events.controller_setup_hint_requested.connect(
            payloads.append
        )

        self.runner._emit_controller_setup_hint(
            reason="controller_name_empty",
            controller_name="adb",
            resource_name="Filtered",
        )

        self.assertEqual(1, len(payloads))
        payload = payloads[0]
        self.assertEqual("adb", payload["controller_name"])
        self.assertEqual("Android 设备", payload["controller_display_name"])
        self.assertEqual(
            ["Win32Controller", "Android 设备"],
            payload["supported_controllers"],
        )

    def test_hint_message_prefers_controller_display_name(self):
        message = MainWindow._controller_setup_hint_message(
            _FakeWindow(),
            {
                "controller_name": "adb",
                "controller_display_name": "Android 设备",
                "supported_controllers": ["Android 设备", "Win32Controller"],
            },
        )

        self.assertIn("Android 设备", message)
        self.assertIn("Android 设备, Win32Controller", message)
        self.assertNotIn("adb", message)


if __name__ == "__main__":
    unittest.main()
