"""CallbackLogProcessor 回调日志转换单元测试。"""

from __future__ import annotations

import unittest

from PySide6.QtCore import QCoreApplication

from app.core.item import RunnerEvents
from app.core.log_processor import CallbackLogProcessor


class CallbackLogProcessorTaskSignalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.events = RunnerEvents()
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


if __name__ == "__main__":
    unittest.main()
