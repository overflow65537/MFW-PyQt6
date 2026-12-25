"""MaaFw 6.0 取消终态在任务流中的单元测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtWidgets import QApplication

from app.common.constants import _CONTROLLER_, _RESOURCE_
from app.core.item import ConfigItem, RunnerEvents, TaskItem
from app.core.runner.maafw import TaskRunResult
from app.core.runner.task_flow import TaskFlowRunner
from app.core.service.i18n_service import I18nService
from app.utils.notice import NoticeTiming


class _Signal:
    def __init__(self):
        self.connect = Mock()


class _ConfigService:
    def __init__(self, configs: dict[str, ConfigItem], bundle_paths: dict[str, str]):
        self.current_config_id = "config-a"
        self.configs = configs
        self.bundle_paths = bundle_paths

    def get_config(self, config_id: str):
        return self.configs.get(config_id)

    def get_bundle_path_for_config(self, config: ConfigItem) -> str:
        return self.bundle_paths[config.item_id]

    def update_config(self, config_id: str, config: ConfigItem) -> bool:
        self.configs[config_id] = config
        return True


def _success_timings(send_notice_mock) -> list[NoticeTiming]:
    return [
        call.args[0]
        for call in send_notice_mock.call_args_list
        if call.args and call.args[0] == NoticeTiming.WHEN_TASK_SUCCESS
    ]


class TaskFlowCancellationTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        root = Path(self.temp_dir.name)
        self.bundle = root / "bundle-a"
        self.bundle.mkdir()
        self.interface = {
            "name": "Bundle A",
            "version": "1.0.0",
            "controller": [{"name": "CtrlA", "type": "adb"}],
            "resource": [{"name": "ResA"}],
            "task": [
                {"name": "Task A", "entry": "EntryA"},
                {"name": "Other A", "entry": "OtherEntryA"},
            ],
            "option": {},
        }
        (self.bundle / "interface.json").write_text(
            json.dumps(self.interface, ensure_ascii=False), encoding="utf-8"
        )
        self.config = ConfigItem(
            name="A",
            item_id="config-a",
            bundle="bundle-a",
            know_task=[],
            tasks=[
                TaskItem(
                    name="Controller",
                    item_id=_CONTROLLER_,
                    is_checked=True,
                    task_option={"controller_type": {"value": "CtrlA"}},
                ),
                TaskItem(
                    name="Resource",
                    item_id=_RESOURCE_,
                    is_checked=True,
                    task_option={"resource": {"value": "ResA"}},
                ),
                TaskItem(
                    name="Task A",
                    item_id="task-a",
                    is_checked=True,
                    task_option={},
                ),
                TaskItem(
                    name="Other A",
                    item_id="other-a",
                    is_checked=True,
                    task_option={},
                ),
            ],
        )
        self.config_service = _ConfigService(
            {"config-a": self.config}, {"config-a": str(self.bundle)}
        )

    def _make_runner(self):
        task_service = SimpleNamespace(
            interface=deepcopy(self.interface),
            builtin_task_loader=SimpleNamespace(
                i18n_service=I18nService(language="zh_cn")
            ),
            get_tasks=Mock(return_value=[]),
            update_task=Mock(return_value=True),
            refresh_hidden_flags=Mock(),
        )
        maafw = SimpleNamespace(
            callback=_Signal(),
            custom_info=_Signal(),
            agent_info=_Signal(),
            resource=object(),
        )
        runner = TaskFlowRunner(
            task_service=task_service,
            config_service=self.config_service,
            runner_events=RunnerEvents(),
            config_id="config-a",
            maafw=maafw,
        )
        runner.load_resources = AsyncMock(return_value=True)
        runner.connect_device = AsyncMock(return_value=True)
        runner.stop_task = AsyncMock()
        runner._get_notice_screenshot_bytes = AsyncMock(return_value=None)
        runner._get_telemetry_screenshot_bytes = AsyncMock(return_value=None)
        runner._validate_base_controller_and_resource = Mock(return_value=None)
        runner._handle_post_action = AsyncMock(return_value=None)
        runner._shutdown_system = Mock()
        runner._shutdown_system_after_notice = AsyncMock()
        runner._close_software = AsyncMock()
        maafw.screencap_test = AsyncMock()
        return runner, maafw

    async def _run_flow(self, runner, maafw, run_task_mock):
        maafw.run_task = run_task_mock
        statuses: list[tuple[str, str]] = []
        telemetry: list[dict] = []
        runner.runner_events.task_status_changed.connect(
            lambda task_id, status: statuses.append((task_id, status))
        )
        runner.runner_events.telemetry.connect(telemetry.append)
        with (
            patch("app.core.runner.task_flow.send_notice") as send_notice_mock,
            patch(
                "app.core.runner.task_flow.emit_holiday_startup_logs",
                new=AsyncMock(),
            ),
            patch(
                "app.core.runner.task_flow.is_resource_run_acknowledged",
                return_value=True,
            ),
        ):
            await runner.run_tasks_flow()
        return statuses, telemetry, send_notice_mock

    async def test_cancelled_result_marks_cancelled_and_skips_success_notice(self):
        runner, maafw = self._make_runner()

        async def fake_run_task(*_args, **_kwargs):
            runner._manual_stop = True
            runner.need_stop = True
            return TaskRunResult.CANCELLED

        statuses, telemetry, send_notice_mock = await self._run_flow(
            runner, maafw, AsyncMock(side_effect=fake_run_task)
        )

        self.assertEqual({"task-a": "cancelled"}, runner._task_results)
        self.assertEqual(1, maafw.run_task.await_count)
        self.assertNotIn(("task-a", "completed"), statuses)
        self.assertIn(("task-a", "cancelled"), statuses)
        self.assertEqual([], _success_timings(send_notice_mock))
        self.assertEqual("run_cancelled", telemetry[-1]["event"])
        self.assertFalse(runner._is_running)

    async def test_stop_requested_while_task_finishes_does_not_mark_completed(self):
        runner, maafw = self._make_runner()

        async def fake_run_task(*_args, **_kwargs):
            runner._manual_stop = True
            runner.need_stop = True
            return TaskRunResult.SUCCEEDED

        statuses, telemetry, send_notice_mock = await self._run_flow(
            runner, maafw, AsyncMock(side_effect=fake_run_task)
        )

        self.assertEqual({"task-a": "cancelled"}, runner._task_results)
        self.assertNotIn(("task-a", "completed"), statuses)
        self.assertIn(("task-a", "cancelled"), statuses)
        self.assertEqual([], _success_timings(send_notice_mock))
        self.assertEqual("run_cancelled", telemetry[-1]["event"])

    async def test_succeeded_result_still_runs_all_tasks_and_notifies(self):
        runner, maafw = self._make_runner()
        statuses, telemetry, send_notice_mock = await self._run_flow(
            runner, maafw, AsyncMock(return_value=TaskRunResult.SUCCEEDED)
        )

        self.assertEqual(
            {"task-a": "completed", "other-a": "completed"}, runner._task_results
        )
        self.assertEqual(2, maafw.run_task.await_count)
        self.assertIn(("task-a", "completed"), statuses)
        self.assertEqual(2, len(_success_timings(send_notice_mock)))
        self.assertEqual("run_finished", telemetry[-1]["event"])


class RunnerRunTaskCancellationTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.task = TaskItem(
            name="Task T",
            item_id="task-t",
            is_checked=True,
            task_option={},
        )
        self.task_service = SimpleNamespace(
            interface={
                "task": [{"name": "Task T", "entry": "Entry T"}],
                "controller": [],
                "resource": [],
                "option": {},
            },
            get_tasks=Mock(return_value=[self.task]),
            update_task=Mock(return_value=True),
            builtin_task_loader=SimpleNamespace(
                i18n_service=I18nService(language="zh_cn")
            ),
        )
        self.maafw = SimpleNamespace(
            callback=_Signal(),
            custom_info=_Signal(),
            agent_info=_Signal(),
            resource=object(),
            run_task=AsyncMock(return_value=TaskRunResult.SUCCEEDED),
        )
        self.runner = TaskFlowRunner(
            task_service=self.task_service,
            config_service=_ConfigService(
                {
                    "config-test": ConfigItem(
                        name="Test",
                        item_id="config-test",
                        bundle="",
                        know_task=[],
                        tasks=[self.task],
                    )
                },
                {},
            ),
            runner_events=RunnerEvents(),
            config_id="config-test",
            maafw=self.maafw,
        )
        self.runner._runtime_interface = {
            "task": [{"name": "Task T", "entry": "Entry T"}],
            "controller": [],
            "resource": [],
            "option": {},
        }
        self.runner._is_task_disabled = Mock(return_value=False)
        self.runner._get_task_execution_info = Mock(
            return_value={"entry": "Entry T", "pipeline_override": {}}
        )
        self.runner._start_task_timeout = Mock()
        self.runner._stop_task_timeout = Mock()
        self.runner._current_task_ok = True

    async def test_cancelled_result_skips_recovery_and_failure_notice(self):
        self.maafw.run_task = AsyncMock(return_value=TaskRunResult.CANCELLED)
        self.runner._try_recover_from_cached_image_failure = AsyncMock()

        with patch("app.core.runner.task_flow.send_notice") as send_notice_mock:
            result = await self.runner.run_task("task-t")

        self.assertEqual("cancelled", result)
        self.runner._try_recover_from_cached_image_failure.assert_not_awaited()
        send_notice_mock.assert_not_called()
        self.assertNotIn("_run_rule_state", self.task.task_option)

    async def test_failed_result_with_stop_request_is_treated_as_cancelled(self):
        self.maafw.run_task = AsyncMock(return_value=False)
        self.runner.need_stop = True
        self.runner._try_recover_from_cached_image_failure = AsyncMock()

        with patch("app.core.runner.task_flow.send_notice") as send_notice_mock:
            result = await self.runner.run_task("task-t")

        self.assertEqual("cancelled", result)
        self.runner._try_recover_from_cached_image_failure.assert_not_awaited()
        send_notice_mock.assert_not_called()

    async def test_recovery_retry_cancelled_does_not_report_failure(self):
        calls = {"count": 0}

        async def fake_run_task(*_args, **_kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                return TaskRunResult.FAILED
            self.runner.need_stop = True
            return TaskRunResult.CANCELLED

        self.maafw.run_task = AsyncMock(side_effect=fake_run_task)
        self.runner._is_cached_image_failure = Mock(return_value=True)
        self.runner._reconnect_controller = AsyncMock(return_value=True)

        with patch("app.core.runner.task_flow.send_notice") as send_notice_mock:
            result = await self.runner.run_task("task-t")

        self.assertEqual("cancelled", result)
        self.assertEqual(2, calls["count"])
        send_notice_mock.assert_not_called()

    async def test_succeeded_result_returns_none(self):
        result = await self.runner.run_task("task-t")

        self.assertIsNone(result)
        self.maafw.run_task.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
