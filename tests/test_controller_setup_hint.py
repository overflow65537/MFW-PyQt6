from __future__ import annotations

import unittest
from PySide6.QtWidgets import QApplication

from app.desktop.preflight import controller_hint
from app.view.main_window.main_window import MainWindow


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
        self.interface = interface

    def supported(self, resource):
        return controller_hint(self.interface, "adb", resource)["supported_controllers"]

    def test_resource_supported_controllers_prefer_label_and_fallback_to_name(self):
        self.assertEqual(
            ["Win32Controller", "Android 设备"],
            self.supported("Filtered"),
        )

    def test_string_controller_constraint_uses_display_label(self):
        self.assertEqual(
            ["Android 设备"],
            self.supported("StringAllowed"),
        )

    def test_unconstrained_resource_lists_all_display_names(self):
        self.assertEqual(
            ["Android 设备", "Win32Controller", "WhitespaceLabel", "NameOnly"],
            self.supported("All"),
        )

    def test_unknown_controller_constraint_falls_back_to_raw_name(self):
        self.interface["resource"].append(
            {"name": "Unknown", "controller": ["missing"]}
        )
        self.assertEqual(
            ["missing"],
            self.supported("Unknown"),
        )

    def test_setup_hint_payload_contains_display_names(self):
        payload = controller_hint(self.interface, "adb", "Filtered")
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
