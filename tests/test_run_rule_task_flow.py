from datetime import datetime
from core_case import CoreCase
from app.core.item import TaskItem
from app.core.model import RunMode, Outcome
from app.core.runner.maafw import TaskRunResult as Native
from app.core.run_rule import (
    default_run_rule_config,
    normalize_run_rule_config,
    append_success,
    default_state,
)


def make_config(**rule_overrides):
    config = default_run_rule_config()
    config["enabled"] = True
    config["rule"].update(rule_overrides)
    return normalize_run_rule_config(config)


class RunRuleTaskFlowTests(CoreCase):
    def setUp(self):
        super().setUp()
        self.rule = make_config(type="quota", period="daily", at="00:00", limit=1)

    def prepare(self, **options):
        self.write(
            [
                TaskItem(
                    "Task T", "task-t", True, {"_speedrun_config": self.rule, **options}
                )
            ],
            interface={"task": [{"name": "Task T", "entry": "Entry"}]},
        )

    def options(self):
        return self.repo.get("A").tasks[2].task_option

    async def test_exhausted_quota_skips_task_without_executing_or_recording(self):
        self.prepare(_run_rule_state=append_success(default_state(), datetime.now()))
        before = self.options()
        result = await self.core.run()
        self.assertEqual(Outcome.SKIPPED, result.outcome)
        self.assertEqual(Outcome.SKIPPED, result.tasks[0].outcome)
        self.native.run_task.assert_not_called()
        self.assertEqual(before, self.options())
        self.assertFalse(self.data("rule")[0]["decision"]["allow"])

    async def test_successful_auto_run_records_once_and_next_is_skipped(self):
        self.prepare()
        self.assertTrue((await self.core.run()).ok)
        self.assertEqual(1, len(self.options()["_run_rule_state"]["successes"]))
        second = await self.core.run(RunMode(start_from="task-t"))
        self.assertEqual(Outcome.SKIPPED, second.outcome)
        self.native.run_task.assert_called_once()

    async def test_manual_single_task_run_bypasses_rule_and_is_not_counted(self):
        self.prepare(_run_rule_state=append_success(default_state(), datetime.now()))
        before = self.options()
        result = await self.core.run(RunMode(task_id="task-t"))
        self.assertEqual(Outcome.SUCCEEDED, result.outcome)
        self.native.run_task.assert_called_once()
        self.assertEqual(before, self.options())
        self.assertEqual([], self.data("rule"))

    async def test_failed_or_cancelled_run_does_not_record_success(self):
        self.prepare()
        for status in (Native.FAILED, Native.CANCELLED):
            self.native.run_task.return_value = status
            self.assertFalse((await self.core.run()).ok)
            self.assertNotIn("_run_rule_state", self.options())

    async def test_invalid_cron_is_allowed_and_logs_warning(self):
        self.rule = make_config(
            type="window", source="cron", within="allow", expression="not a cron"
        )
        self.prepare()
        self.assertTrue((await self.core.run()).ok)
        self.native.run_task.assert_called_once()
        self.assertIn({"code": "INVALID_CRON"}, self.data("warning"))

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
        self.rule = old_config
        self.prepare(_speedrun_state=old_state)
        result = await self.core.run()
        self.assertEqual(Outcome.SKIPPED, result.outcome)
        self.native.run_task.assert_not_called()
        self.assertEqual(1, self.data("rule")[0]["decision"]["used"])
        # The CLI prepares old data in memory, without an editor write.
        self.assertEqual(old_state, self.options()["_speedrun_state"])

    async def test_notifications_follow_actual_outcome_and_setting(self):
        self.rule["notify"] = {"system": True, "external": True, "when": "skipped"}
        self.prepare()
        await self.core.run()
        await self.core.run()
        decisions = self.data("rule")
        self.assertEqual([False, True], [e["system"] for e in decisions])
        self.assertEqual([False, True], [e["external"] for e in decisions])
        self.rule["notify"]["when"] = "allowed"
        self.prepare()
        await self.core.run()
        self.assertTrue(self.data("rule")[-1]["external"])

    async def test_recovery_preserves_rule_and_override_and_counts_only_once(self):
        self.prepare()
        self.native.has_cached_image_error.return_value = True
        self.native.run_task.side_effect = [Native.FAILED, Native.SUCCEEDED]
        result = await self.core.run()
        self.assertEqual(Outcome.SUCCEEDED, result.outcome)
        self.assertEqual(1, len(self.data("rule")))
        self.assertEqual(1, len(self.options()["_run_rule_state"]["successes"]))
        calls = self.native.run_task.call_args_list
        self.assertEqual(calls[0], calls[1])

    async def test_save_failure_does_not_rerun_device_action(self):
        from unittest.mock import patch

        self.prepare()
        with patch.object(self.repo, "update", side_effect=OSError("full")):
            result = await self.core.run()
        self.native.run_task.assert_called_once()
        self.assertEqual(Outcome.SUCCEEDED, result.tasks[0].outcome)
        self.assertEqual(("RULE_SAVE_FAILED",), result.save_errors)
        self.assertFalse(result.ok)
