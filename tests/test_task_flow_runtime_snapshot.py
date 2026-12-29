from __future__ import annotations

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtWidgets import QApplication

from app.common.constants import _CONTROLLER_, _RESOURCE_, POST_ACTION
from app.core.item import ConfigItem, RunnerEvents, TaskItem
from app.core.runner.task_flow import TaskFlowExecutionError, TaskFlowRunner
from app.core.service.i18n_service import I18nService
from app.core.service.interface_manager import InterfaceManager


class _Signal:
    def __init__(self):
        self.connect = Mock()


class _ConfigService:
    def __init__(self, configs: dict[str, ConfigItem], bundle_paths: dict[str, str]):
        self.current_config_id = "config-a"
        self.configs = configs
        self.bundle_paths = bundle_paths
        self.update_calls: list[tuple[str, ConfigItem]] = []

    def get_config(self, config_id: str):
        return self.configs.get(config_id)

    def get_bundle_path_for_config(self, config: ConfigItem) -> str:
        return self.bundle_paths[config.item_id]

    def update_config(self, config_id: str, config: ConfigItem) -> bool:
        self.configs[config_id] = config
        self.update_calls.append((config_id, config))
        return True


class TaskFlowRuntimeSnapshotTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.bundle_a = root / "bundle-a"
        self.bundle_b = root / "bundle-b"
        self.bundle_a.mkdir()
        self.bundle_b.mkdir()
        self.interface_a = {
            "name": "Bundle A",
            "version": "1.0.0",
            "controller": [{"name": "CtrlA", "type": "adb"}],
            "resource": [{"name": "ResA"}],
            "task": [
                {
                    "name": "Task A",
                    "entry": "EntryA",
                    "pipeline_override": {"Base": {"action": "ActionA"}},
                },
                {"name": "Other A", "entry": "OtherEntryA"},
            ],
            "option": {},
        }
        self.interface_b = {
            "name": "Bundle B",
            "version": "2.0.0",
            "controller": [{"name": "CtrlB", "type": "win32"}],
            "resource": [{"name": "ResB"}],
            "task": [{"name": "Task B", "entry": "EntryB"}],
            "option": {},
        }
        (self.bundle_a / "interface.json").write_text(
            json.dumps(self.interface_a, ensure_ascii=False), encoding="utf-8"
        )
        (self.bundle_b / "interface.json").write_text(
            json.dumps(self.interface_b, ensure_ascii=False), encoding="utf-8"
        )

        self.config_a = ConfigItem(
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
                    task_option={
                        "resource": {"value": "ResA"},
                        "setting_options": {"quality": {"value": "A"}},
                    },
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
                    task_option={"value": "initial"},
                ),
            ],
        )
        self.config_b = ConfigItem(
            name="B",
            item_id="config-b",
            bundle="bundle-b",
            know_task=[],
            tasks=[
                TaskItem(
                    name="Controller",
                    item_id=_CONTROLLER_,
                    is_checked=True,
                    task_option={"controller_type": {"value": "CtrlB"}},
                ),
                TaskItem(
                    name="Resource",
                    item_id=_RESOURCE_,
                    is_checked=True,
                    task_option={
                        "resource": {"value": "ResB"},
                        "setting_options": {"quality": {"value": "B"}},
                    },
                ),
                TaskItem(
                    name="Task B",
                    item_id="task-b",
                    is_checked=True,
                    task_option={},
                ),
            ],
        )
        self.config_service = _ConfigService(
            {"config-a": self.config_a, "config-b": self.config_b},
            {
                "config-a": str(self.bundle_a),
                "config-b": str(self.bundle_b),
            },
        )
        source_i18n = I18nService(language="zh_cn")
        source_i18n.set_translations("zh_cn", {"hello": "A translation"})
        self.task_service = SimpleNamespace(
            interface=deepcopy(self.interface_a),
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
            task_service=self.task_service,
            config_service=self.config_service,
            runner_events=RunnerEvents(),
            config_id="config-a",
            maafw=maafw,
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_background_migration_uses_target_bundle_after_interface_load(self):
        self.config_a.tasks = []
        self.config_a.global_options = {"legacy": "A"}
        self.config_service.current_config_id = "config-b"
        self.task_service.interface = self.interface_b
        self.assertTrue(self.runner._prepare_runtime_snapshot())
        self.runner._reload_interface_for_current_bundle()
        self.assertEqual("CtrlA", self.runner._get_current_controller_name())
        self.assertEqual("ResA", self.runner._get_current_resource_name())
        self.assertEqual({"legacy": "A"}, self.runner._runtime_setting_options)
        self.assertEqual([], self.config_service.update_calls)

    def test_snapshot_remains_bound_to_config_a_after_ui_switch(self):
        self.assertTrue(self.runner._prepare_runtime_snapshot())
        self.runner._reload_interface_for_current_bundle()

        self.config_service.current_config_id = "config-b"

        self.assertEqual("task-a", self.runner._get_task("task-a").item_id)
        self.assertIsNone(self.runner._get_task("task-b"))
        self.assertEqual(str(self.bundle_a), self.runner.bundle_path)
        self.assertEqual(
            {"quality": {"value": "A"}},
            self.runner._runtime_setting_options,
        )
        self.assertEqual("Bundle A", self.runner._runtime_interface["name"])
        execution = self.runner._get_task_execution_info("task-a")
        self.assertEqual("EntryA", execution["entry"])
        self.assertEqual(
            {"Base": {"action": "ActionA"}}, execution["pipeline_override"]
        )

    def test_background_upgrade_applies_defaults_without_opening_options(self):
        self.interface_a["task"][0]["option"] = ["new", "other_resource"]
        self.interface_a["option"]["new"] = {
            "resource": "ResA",
            "cases": [{"name": "on", "pipeline_override": {"Claim": {"enabled": True}}}]
        }
        self.interface_a["option"]["other_resource"] = {
            "resource": "ResB",
            "cases": [{"name": "on", "pipeline_override": {"Other": {"enabled": True}}}]
        }
        (self.bundle_a / "interface.json").write_text(
            json.dumps(self.interface_a), encoding="utf-8"
        )
        self.config_service.current_config_id = "config-b"
        self.task_service.interface = self.interface_b
        synced = []
        self.runner.runner_events.task_options_synced.connect(synced.append)
        self.assertTrue(self.runner._prepare_runtime_snapshot())
        self.runner._reload_interface_for_current_bundle()
        execution = self.runner._get_task_execution_info("task-a")
        self.assertTrue(execution["pipeline_override"]["Claim"]["enabled"])
        self.assertNotIn("Other", execution["pipeline_override"])
        self.assertEqual(["config-a"], synced)
        self.assertEqual(["config-a"], [key for key, _ in self.config_service.update_calls])
        live = self.config_service.configs["config-a"].tasks[2]
        self.assertEqual(["new", "other_resource"], live.unread_options)
        self.assertEqual({"value": "on"}, live.task_option["new"])
        self.assertEqual({}, self.config_b.tasks[-1].task_option)

        # 用户在执行过程中查看、修改同一任务，后续运行规则写回不能恢复旧状态。
        live.unread_options.clear()
        live.task_option["new"]["value"] = "off"
        snapshot = self.runner._get_task("task-a")
        self.assertEqual(["new", "other_resource"], snapshot.unread_options)
        self.assertEqual("on", snapshot.task_option["new"]["value"])
        self.runner._resolve_speedrun_config(snapshot)
        latest = self.config_service.configs["config-a"].tasks[2]
        self.assertIn("_speedrun_config", latest.task_option)
        self.assertEqual([], latest.unread_options)
        self.assertEqual("off", latest.task_option["new"]["value"])

    def test_ui_edits_do_not_mutate_snapshot_and_persistence_merges_latest_config(self):
        self.assertTrue(self.runner._prepare_runtime_snapshot())
        snapshot_task = self.runner._get_task("task-a")

        live_a = self.config_service.configs["config-a"]
        next(task for task in live_a.tasks if task.item_id == "task-a").task_option[
            "ui_edit"
        ] = True
        next(task for task in live_a.tasks if task.item_id == "other-a").task_option[
            "value"
        ] = "edited while running"
        self.config_service.current_config_id = "config-b"

        self.assertNotIn("ui_edit", snapshot_task.task_option)

        runtime_update = deepcopy(snapshot_task)
        runtime_update.task_option["runtime_update"] = True
        self.assertTrue(self.runner._persist_runtime_task_update(runtime_update))

        persisted_a = self.config_service.configs["config-a"]
        persisted_b = self.config_service.configs["config-b"]
        self.assertTrue(
            next(task for task in persisted_a.tasks if task.item_id == "task-a")
            .task_option["runtime_update"]
        )
        self.assertEqual(
            "edited while running",
            next(task for task in persisted_a.tasks if task.item_id == "other-a")
            .task_option["value"],
        )
        self.assertEqual("Task B", persisted_b.tasks[-1].name)
        self.assertEqual("config-a", self.config_service.update_calls[-1][0])

    def test_checkbox_limits_only_apply_to_active_branches_and_scopes(self):
        self.assertTrue(self.runner._prepare_runtime_snapshot())
        interface = self.runner._runtime_interface
        interface["task"][0]["option"] = ["parent"]
        interface["setting"] = [{"option": ["other"]}]
        interface["option"] = {
            "parent": {"cases": [{"name": "off"}, {"name": "on", "option": ["flags"]}]},
            "flags": {"type": "checkbox", "min_count": 1, "cases": [{"name": "x"}]},
            "other": {"type": "checkbox", "min_count": 1, "resource": ["ResB"]},
        }
        self.runner._runtime_setting_options = {"other": {"value": []}}
        parent = {"value": "off", "branches": {"on": {"flags": {"value": [], "hidden": True}}}}
        self.runner._get_task("task-a").task_option["parent"] = parent
        self.assertIsNone(self.runner._validate_checkbox_selection_limits())
        parent["value"] = "on"
        self.assertIn("flags", self.runner._validate_checkbox_selection_limits())
        parent["branches"]["on"]["flags"]["value"] = ["x"]
        self.assertIsNone(self.runner._validate_checkbox_selection_limits())

    def test_runner_write_preserves_edits_and_does_not_restore_removed_tasks(self):
        self.assertTrue(self.runner._prepare_runtime_snapshot())
        task = self.runner._get_task("task-a")
        edited = self.config_a.tasks[2]
        edited.is_checked = False
        edited.task_option["_speedrun_config"] = {"enabled": False}
        task.task_option["_speedrun_config"] = {"enabled": True}
        task.task_option["_run_rule_state"] = {"successes": ["first"]}
        self.assertTrue(self.runner._persist_runtime_task_update(task))
        saved = self.config_service.configs["config-a"].tasks[2]
        self.assertFalse(saved.is_checked)
        self.assertFalse(saved.task_option["_speedrun_config"]["enabled"])
        self.assertEqual(["first"], saved.task_option["_run_rule_state"]["successes"])
        self.config_service.configs["config-a"].tasks.remove(saved)
        self.assertFalse(self.runner._persist_runtime_task_update(task))
        self.assertNotIn("task-a", [t.item_id for t in self.config_service.configs["config-a"].tasks])

    async def test_filtered_pretask_keeps_its_original_option_index(self):
        from app.common.constants import _PRETASK_

        self.config_a.tasks.append(TaskItem("PreTask", _PRETASK_, True, {
            "pretask_entries": [
                {"options": {"mode": "wrong"}},
                {"options": {"mode": "correct"}},
            ]
        }))
        self.assertTrue(self.runner._prepare_runtime_snapshot())
        self.runner._runtime_interface["option"]["mode"] = {"cases": [{"name": "correct"}]}
        self.runner._runtime_interface["pretask"] = [
            {"resource": ["ResB"], "exec": "skipped"},
            {"resource": ["ResA"], "exec": "active", "option": ["mode"]},
        ]
        process = SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))
        with patch("asyncio.create_subprocess_exec", new=AsyncMock(return_value=process)) as start:
            self.assertTrue(await self.runner._execute_pretasks())
        start.assert_awaited_once()
        self.assertEqual({"mode": "correct"}, json.loads(start.await_args.args[-1]))

    async def test_snapshot_failure_is_reported_after_cleanup(self):
        self.runner._prepare_runtime_snapshot = Mock(return_value=False)
        self.runner.stop_task = AsyncMock()
        telemetry = []
        user_logs = []
        self.runner.runner_events.telemetry.connect(telemetry.append)
        self.runner.runner_events.log_output.connect(
            lambda level, text: user_logs.append((level, text))
        )

        with (
            patch("app.core.runner.task_flow.send_notice"),
            patch(
                "app.core.runner.task_flow.emit_holiday_startup_logs",
                new=AsyncMock(),
            ),
        ):
            with self.assertRaises(TaskFlowExecutionError) as caught:
                await self.runner.run_tasks_flow()

        self.runner.stop_task.assert_awaited_once_with(post_stop=False)
        self.assertFalse(self.runner._is_running)
        self.assertEqual("run_failed", telemetry[-1]["event"])
        reason = str(caught.exception)
        matching = [text for level, text in user_logs if reason in text]
        self.assertEqual(matching, [reason])
        self.assertTrue(caught.exception.user_notified)

    async def test_snapshot_exception_is_reported_after_cleanup(self):
        self.runner._prepare_runtime_snapshot = Mock(
            side_effect=RuntimeError("snapshot failed")
        )
        self.runner.stop_task = AsyncMock()
        telemetry = []
        user_logs = []
        self.runner.runner_events.telemetry.connect(telemetry.append)
        self.runner.runner_events.log_output.connect(
            lambda level, text: user_logs.append((level, text))
        )

        with (
            patch("app.core.runner.task_flow.send_notice"),
            patch(
                "app.core.runner.task_flow.emit_holiday_startup_logs",
                new=AsyncMock(),
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "snapshot failed") as caught:
                await self.runner.run_tasks_flow()

        self.runner.stop_task.assert_awaited_once_with(post_stop=False)
        self.assertFalse(self.runner._is_running)
        self.assertEqual("run_failed", telemetry[-1]["event"])
        self.assertEqual("snapshot failed", telemetry[-1].get("error"))
        error_logs = [text for level, text in user_logs if level == "ERROR"]
        self.assertEqual(error_logs, ["Task flow error: snapshot failed"])
        self.assertTrue(getattr(caught.exception, "user_notified", False))

    async def test_cleanup_failure_sets_final_telemetry_to_failed(self):
        self.runner.need_stop = True
        self.runner.stop_task = AsyncMock(side_effect=RuntimeError("cleanup failed"))
        telemetry = []
        self.runner.runner_events.telemetry.connect(telemetry.append)

        with (
            patch("app.core.runner.task_flow.send_notice"),
            patch(
                "app.core.runner.task_flow.emit_holiday_startup_logs",
                new=AsyncMock(),
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "cleanup failed"):
                await self.runner.run_tasks_flow()

        self.assertFalse(self.runner._is_running)
        self.assertEqual("run_failed", telemetry[-1]["event"])

    async def test_stop_before_first_timeslice_stays_cancelled(self):
        self.runner.need_stop = True
        self.runner._manual_stop = True
        self.runner.stop_task = AsyncMock()
        telemetry = []
        self.runner.runner_events.telemetry.connect(telemetry.append)

        with (
            patch("app.core.runner.task_flow.send_notice") as send_notice_mock,
            patch(
                "app.core.runner.task_flow.emit_holiday_startup_logs",
                new=AsyncMock(),
            ),
        ):
            await self.runner.run_tasks_flow()

        self.assertTrue(self.runner._manual_stop)
        self.assertFalse(self.runner._is_running)
        self.assertEqual("run_cancelled", telemetry[-1]["event"])
        send_notice_mock.assert_not_called()

    def _post_action_state(self, **overrides) -> dict:
        state = {
            "none": False,
            "shutdown": False,
            "close_controller": False,
            "close_software": False,
            "run_other": False,
            "run_program": False,
            "always_run": False,
            "target_config": "",
            "program_path": "",
            "program_args": "",
        }
        state.update(overrides)
        return state

    async def _run_flow_for_post_action(
        self,
        post_action: dict,
        *,
        task_elapsed: float,
        setup_elapsed: float = 0.0,
    ) -> list[tuple[str, str]]:
        self.config_a.tasks.append(
            TaskItem(
                name="Post-Action",
                item_id=POST_ACTION,
                is_checked=True,
                task_option={"post_action": post_action},
            )
        )
        clock = {"now": 1_000.0}

        async def fake_run_task(*_args, **_kwargs):
            clock["now"] += task_elapsed
            return True

        async def fake_load_resources(*_args, **_kwargs):
            clock["now"] += setup_elapsed
            return True

        self.task_service.refresh_hidden_flags = Mock()
        self.runner.load_resources = AsyncMock(side_effect=fake_load_resources)
        self.runner.connect_device = AsyncMock(return_value=True)
        self.runner.run_task = AsyncMock(side_effect=fake_run_task)
        self.runner.stop_task = AsyncMock()
        self.runner._get_notice_screenshot_bytes = AsyncMock(return_value=None)
        self.runner._get_telemetry_screenshot_bytes = AsyncMock(return_value=None)
        self.runner._validate_base_controller_and_resource = Mock(return_value=None)
        self.runner._handle_post_action = AsyncMock(return_value=None)
        # 兜底：任何测试都绝不能在本机真的执行关机或退出软件。
        self.runner._shutdown_system = Mock()
        self.runner._shutdown_system_after_notice = AsyncMock()
        self.runner._close_software = AsyncMock()
        self.runner.maafw.screencap_test = AsyncMock()

        user_logs: list[tuple[str, str]] = []
        self.runner.runner_events.log_output.connect(
            lambda level, text: user_logs.append((level, text))
        )

        with (
            patch("app.core.runner.task_flow.send_notice"),
            patch(
                "app.core.runner.task_flow.emit_holiday_startup_logs",
                new=AsyncMock(),
            ),
            patch(
                "app.core.runner.task_flow.is_resource_run_acknowledged",
                return_value=True,
            ),
            patch(
                "app.core.runner.task_flow._time.monotonic",
                side_effect=lambda: clock["now"],
            ),
        ):
            await self.runner.run_tasks_flow()
        return user_logs

    @staticmethod
    def _post_action_skip_warnings(
        user_logs: list[tuple[str, str]],
    ) -> list[str]:
        return [
            text
            for level, text in user_logs
            if level == "WARNING"
            and ("Post-actions were skipped." in text or "跳过完成后操作" in text)
        ]

    async def test_short_runtime_skips_post_action_and_warns_user_log(self):
        user_logs = await self._run_flow_for_post_action(
            self._post_action_state(shutdown=True),
            task_elapsed=0.4,
        )

        self.runner._handle_post_action.assert_not_awaited()
        self.runner._shutdown_system.assert_not_called()
        self.runner._shutdown_system_after_notice.assert_not_awaited()
        self.assertEqual(len(self._post_action_skip_warnings(user_logs)), 1)
        self.assertFalse(self.runner._is_running)
        self.assertIsNone(self.runner._task_flow_started_at)

    async def test_runtime_at_least_three_seconds_runs_post_action(self):
        user_logs = await self._run_flow_for_post_action(
            self._post_action_state(shutdown=True),
            task_elapsed=3.0,
        )

        self.runner._handle_post_action.assert_awaited_once()
        self.assertEqual(self._post_action_skip_warnings(user_logs), [])

    async def test_flow_setup_time_counts_toward_runtime(self):
        user_logs = await self._run_flow_for_post_action(
            self._post_action_state(shutdown=True),
            setup_elapsed=2.6,
            task_elapsed=0.5,
        )

        self.runner._handle_post_action.assert_awaited_once()
        self.assertEqual(self._post_action_skip_warnings(user_logs), [])

    async def test_short_runtime_skips_post_action_even_when_always_run_enabled(self):
        user_logs = await self._run_flow_for_post_action(
            self._post_action_state(shutdown=True, always_run=True),
            task_elapsed=0.5,
        )

        self.runner._handle_post_action.assert_not_awaited()
        self.assertEqual(len(self._post_action_skip_warnings(user_logs)), 1)

    async def test_short_runtime_without_configured_action_does_not_warn(self):
        user_logs = await self._run_flow_for_post_action(
            self._post_action_state(none=True),
            task_elapsed=0.2,
        )

        self.runner._handle_post_action.assert_awaited_once()
        self.assertEqual(self._post_action_skip_warnings(user_logs), [])

    def test_builtin_loader_translation_is_frozen_per_runner(self):
        source_i18n = self.task_service.builtin_task_loader.i18n_service
        self.assertEqual(
            "A translation",
            self.runner._builtin_task_loader.i18n_service.translate_text("$hello"),
        )

        source_i18n.set_translations("zh_cn", {"hello": "B translation"})

        self.assertEqual(
            "A translation",
            self.runner._builtin_task_loader.i18n_service.translate_text("$hello"),
        )
        self.assertEqual("B translation", source_i18n.translate_text("$hello"))

    def test_isolated_interface_managers_do_not_share_reload_state(self):
        singleton_before = InterfaceManager()
        manager_a = InterfaceManager.create_isolated(self.bundle_a / "interface.json")
        manager_b = InterfaceManager.create_isolated(self.bundle_b / "interface.json")

        self.assertIsNot(manager_a, manager_b)
        self.assertEqual("Bundle A", manager_a.get_interface()["name"])
        self.assertEqual("Bundle B", manager_b.get_interface()["name"])
        self.assertEqual("Bundle A", manager_a.get_interface()["name"])
        self.assertIs(singleton_before, InterfaceManager())


if __name__ == "__main__":
    unittest.main()
