"""CallbackLogProcessor 回调日志转换单元测试。"""

from __future__ import annotations

import unittest

from PySide6.QtCore import QCoreApplication

from app.desktop.signals import RuntimeSignals
from app.desktop.log_processor import CallbackLogProcessor


class CallbackLogProcessorTaskSignalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.events = RuntimeSignals()
        self.processor = CallbackLogProcessor(self.events)
        self.logs: list[tuple[str, str]] = []
        self.events.log_output.connect(
            lambda level, text: self.logs.append((level, text))
        )

    def test_task_cancelled_signal_logs_cancel_message(self):
        self.processor._on_callback({"name": "task", "status": 4, "task": "Entry"})

        self.assertEqual(1, len(self.logs))
        level, message = self.logs[0]
        self.assertEqual("INFO", level)
        self.assertTrue(message.startswith("Task execution cancelled: "))
        self.assertTrue(message.endswith("Entry"))

    def test_task_start_and_failed_signals_keep_existing_behaviour(self):
        self.processor._on_callback({"name": "task", "status": 1, "task": "Entry"})
        self.processor._on_callback({"name": "task", "status": 3, "task": "Entry"})
        self.processor._on_callback({"name": "task", "status": 2, "task": "Entry"})

        self.assertEqual(2, len(self.logs))
        self.assertEqual("INFO", self.logs[0][0])
        self.assertTrue(self.logs[0][1].startswith("Task started execution: "))
        self.assertEqual("ERROR", self.logs[1][0])
        self.assertTrue(self.logs[1][1].startswith("Task execution failed: "))

    def test_task_cancelled_post_stop_signal_is_skipped(self):
        self.processor._on_callback(
            {"name": "task", "status": 4, "task": "MaaNS::Tasker::post_stop"}
        )

        self.assertEqual([], self.logs)


class CallbackLogProcessorResourceSignalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.events = RuntimeSignals()
        self.processor = CallbackLogProcessor(self.events)
        self.logs: list[tuple[str, str]] = []
        self.events.log_output.connect(
            lambda level, text: self.logs.append((level, text))
        )

    def test_resource_failed_without_errors_keeps_original_message(self):
        self.processor._on_callback({"name": "resource", "status": 3})
        self.processor._on_callback(
            {
                "name": "resource",
                "status": 3,
                "res_id": 7,
                "path": "bundle",
                "errors": None,
            }
        )
        self.processor._on_callback(
            {"name": "resource", "status": 3, "errors": []}
        )

        self.assertEqual(
            [
                ("ERROR", "Resource Loading Failed"),
                ("ERROR", "Resource Loading Failed"),
                ("ERROR", "Resource Loading Failed"),
            ],
            self.logs,
        )

    def test_resource_failed_with_errors_emits_total_and_first_three(self):
        errors = [
            {
                "code": "path_not_found",
                "file": "pipeline/a.json",
                "pointer": "/task/0",
            },
            {
                "code": "duplicate_node",
                "node": "ClickStart",
                "field": "recognition",
            },
            {
                "code": "node_reference_not_found",
                "node": "Next",
                "target": "Missing",
                "extra": "ignored",
            },
            {"code": "load_failed"},
        ]

        self.processor._on_callback(
            {
                "name": "resource",
                "status": 3,
                "res_id": 7,
                "path": "bundle",
                "errors": errors,
            }
        )

        self.assertEqual(5, len(self.logs))
        self.assertTrue(all(level == "ERROR" for level, _text in self.logs))
        self.assertEqual("Resource Loading Failed", self.logs[0][1])
        self.assertIn("4", self.logs[1][1])
        self.assertIn("3", self.logs[1][1])
        self.assertEqual(
            "1. path_not_found file=pipeline/a.json pointer=/task/0",
            self.logs[2][1],
        )
        self.assertEqual(
            "2. duplicate_node node=ClickStart field=recognition",
            self.logs[3][1],
        )
        self.assertEqual(
            "3. node_reference_not_found node=Next target=Missing",
            self.logs[4][1],
        )
        self.assertFalse(
            any("load_failed" in text for _level, text in self.logs)
        )


if __name__ == "__main__":
    unittest.main()
