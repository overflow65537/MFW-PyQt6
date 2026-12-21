from __future__ import annotations

import os
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.core.item import RunnerEvents, TaskItem
from app.core.run_rule import (
    append_success,
    default_run_rule_config,
    default_state,
    evaluate_run_rule,
    normalize_run_rule_config,
)
from app.core.runner.task_flow import TaskFlowRunner
from app.core.service.i18n_service import I18nService


class _Signal:
    def __init__(self):
        self.connect = Mock()


class _ConfigService:
    def __init__(self, tasks):
        self.current_config_id = "config-test"
        self.tasks = tasks
        self.update_calls = []

    def get_config(self, config_id):
        return SimpleNamespace(tasks=self.tasks)

    def update_config(self, config_id, config):
        self.update_calls.append((config_id, config))
        return True


def make_config(**rule_overrides):
    config = default_run_rule_config()
    config["enabled"] = True
    config["rule"].update(rule_overrides)
    return normalize_run_rule_config(config)


class RunRuleTaskFlowTests(unittest.IsolatedAsyncioTestCase):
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
        self.update_task = Mock(return_value=True)
        self.task_service = SimpleNamespace(
            interface={
                "task": [{"name": "Task T", "entry": "Entry T"}],
                "controller": [],
                "resource": [],
                "option": {},
            },
            get_tasks=Mock(return_value=[self.task]),
            update_task=self.update_task,
            builtin_task_loader=SimpleNamespace(
                i18n_service=I18nService(language="zh_cn")
            ),
        )
        self.maafw = SimpleNamespace(
            callback=_Signal(),
            custom_info=_Signal(),
            agent_info=_Signal(),
            resource=object(),
            run_task=AsyncMock(return_value=True),
        )
        self.runner = TaskFlowRunner(
            task_service=self.task_service,
            config_service=_ConfigService([self.task]),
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
        self.logs: list[tuple[str, str]] = []
        self.runner.runner_events.log_output.connect(
            lambda level, text: self.logs.append((level, text))
        )

    async def test_exhausted_quota_skips_task_without_executing_or_recording(self):
        self.task.task_option["_speedrun_config"] = make_config(
            type="quota", period="daily", at="00:00", limit=1
        )
        self.task.task_option["_run_rule_state"] = append_success(
            default_state(), datetime.now()
        )
        before = self.task.task_option["_run_rule_state"]["successes"][:]

        result = await self.runner.run_task("task-t")

        self.assertEqual(result, "skipped")
        self.maafw.run_task.assert_not_awaited()
        self.assertEqual(
            self.task.task_option["_run_rule_state"]["successes"], before
        )
        self.assertTrue(
            any("Run rule skipped task 'Task T'" in text for _, text in self.logs)
        )

    async def test_successful_auto_run_records_once_and_next_is_skipped(self):
        self.task.task_option["_speedrun_config"] = make_config(
            type="quota", period="daily", at="00:00", limit=1
        )

        await self.runner.run_task("task-t")
        self.maafw.run_task.assert_awaited_once()
        successes = self.task.task_option["_run_rule_state"]["successes"]
        self.assertEqual(len(successes), 1)
        self.assertTrue(self.update_task.called)

        second = await self.runner.run_task("task-t")
        self.assertEqual(second, "skipped")
        self.maafw.run_task.assert_awaited_once()

    async def test_manual_single_task_run_bypasses_rule_and_is_not_counted(self):
        self.task.task_option["_speedrun_config"] = make_config(
            type="quota", period="daily", at="00:00", limit=1
        )
        self.task.task_option["_run_rule_state"] = append_success(
            default_state(), datetime.now()
        )
        before = self.task.task_option["_run_rule_state"]["successes"][:]

        result = await self.runner.run_task("task-t", skip_speedrun=True)

        self.assertIsNone(result)
        self.maafw.run_task.assert_awaited_once()
        self.assertEqual(self.task.task_option["_run_rule_state"]["successes"], before)

    async def test_failed_run_does_not_record_success(self):
        self.task.task_option["_speedrun_config"] = make_config(
            type="quota", period="daily", at="00:00", limit=1
        )
        self.maafw.run_task = AsyncMock(return_value=False)
        self.runner._try_recover_from_cached_image_failure = AsyncMock(
            return_value=False
        )
        self.runner._manual_stop = True

        await self.runner.run_task("task-t")

        self.maafw.run_task.assert_awaited_once()
        self.assertNotIn("_run_rule_state", self.task.task_option)

    async def test_invalid_cron_is_allowed_and_logs_warning(self):
        self.task.task_option["_speedrun_config"] = make_config(
            type="window",
            source="cron",
            within="allow",
            expression="not a cron",
        )

        result = await self.runner.run_task("task-t")

        self.assertIsNone(result)
        self.maafw.run_task.assert_awaited_once()
        self.assertTrue(
            any(level == "WARNING" and "invalid" in text.lower() for level, text in self.logs)
        )

    async def test_old_runtime_state_migrates_and_gates_the_task(self):
        old_time = datetime.now().replace(microsecond=0)
        old_config = {
            "enabled": True,
            "condition": {
                "type": "run_count",
                "period": "daily",
                "count": 1,
                "refresh_hour": 0,
            },
            "action": {"type": "normal_run"},
        }
        old_state = {
            "last_runtime": [old_time.isoformat()],
            "remaining_count": 0,
            "run_count": 1,
            "period_key": f"daily:{old_time.replace(hour=0, minute=0, second=0).isoformat()}",
            "period_start": old_time.replace(
                hour=0, minute=0, second=0, microsecond=0
            ).isoformat(),
        }
        self.task.task_option["_speedrun_config"] = old_config
        self.task.task_option["_speedrun_state"] = old_state

        result = await self.runner.run_task("task-t")

        self.assertEqual(result, "skipped")
        self.maafw.run_task.assert_not_awaited()
        self.assertNotIn("_speedrun_state", self.task.task_option)
        migrated = self.task.task_option["_speedrun_config"]
        self.assertEqual(migrated["schema"], 2)
        self.assertEqual(
            self.task.task_option["_run_rule_state"]["legacy_baseline"]["count"], 1
        )

    async def test_notifications_follow_actual_outcome_and_setting(self):
        notifications: list[str] = []
        self.runner.runner_events.focus_notification.connect(notifications.append)
        config = make_config(
            type="quota", period="daily", at="00:00", limit=1
        )
        allowed = evaluate_run_rule(config, default_state(), datetime.now())
        exhausted_state = append_success(default_state(), datetime.now())
        skipped = evaluate_run_rule(config, exhausted_state, datetime.now())
        self.assertTrue(allowed.allow)
        self.assertFalse(skipped.allow)

        config["notify"] = {"system": True, "external": False, "when": "skipped"}
        with patch("app.core.runner.task_flow.send_all_enabled_channels") as external:
            self.runner._notify_run_rule_outcome(self.task, config, allowed)
            self.assertEqual(notifications, [])
            self.runner._notify_run_rule_outcome(self.task, config, skipped)
            self.assertEqual(len(notifications), 1)
            self.assertIn("Task T", notifications[0])
            external.assert_not_called()

        config["notify"] = {"system": True, "external": True, "when": "allowed"}
        with patch("app.core.runner.task_flow.send_all_enabled_channels") as external:
            self.runner._notify_run_rule_outcome(self.task, config, skipped)
            self.assertEqual(len(notifications), 1)
            self.runner._notify_run_rule_outcome(self.task, config, allowed)
            self.assertEqual(len(notifications), 2)
            external.assert_called_once()
            self.assertEqual(external.call_args.args[0], "任务条件通知")
