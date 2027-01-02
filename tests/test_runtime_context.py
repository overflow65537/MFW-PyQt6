"""Desktop integration through real Core, disk and QObject signals. No native device."""

import asyncio
import threading
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtWidgets import QApplication

from core_case import CoreCase, fake_native, write_case
from app.common.config import cfg
from app.desktop.facade.runtime_facade import RuntimeFacade
from app.presentation.task.logs import RuntimeLogBinding
from app.core.model import CoreError, Event, Outcome
from app.core.runner.maafw import TaskRunResult
from app.desktop.coordinator import ServiceCoordinator
from app.desktop.instances import InstanceManager
from app.desktop.runtime_context import RuntimeState
from app.desktop.signals import ViewSignalBus


class DesktopCase(CoreCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        write_case(self.root, "A", trusted=False)
        write_case(self.root, "B", trusted=False)
        self.signals = ViewSignalBus()
        self.active = []
        self.refreshed = []

        def activate(config_id: str) -> bool:
            self.active.append(config_id)
            return True

        self.manager = InstanceManager(
            self.repo,
            self.signals,
            activate=activate,
            refresh=self.refreshed.append,
        )
        self.addAsyncCleanup(self.manager.close)
        self.other = fake_native()
        with patch("app.core.core.MaaFW", side_effect=[self.native, self.other]):
            self.a, self.b = [self.manager.get(key) for key in ("A", "B")]
        self.prompts = asyncio.Queue()
        self.manager.prompt = self.prompts.put_nowait
        self.multi = True
        original = cfg.get

        def preference(item):
            if item is cfg.multi_instance_enabled:
                return self.multi
            return original(item)

        self.enterContext(patch.object(cfg, "get", side_effect=preference))
        self.broadcast = self.enterContext(patch("app.utils.notice.broadcast_enabled_notices"))

    def trust_both(self):
        for key in ("A", "B"):
            write_case(self.root, key)

    def block(self, native):
        entered, allow = threading.Event(), threading.Event()

        def run(*args):
            entered.set()
            allow.wait(5)
            return TaskRunResult.SUCCEEDED

        native.run_task.side_effect = run
        native.request_stop.side_effect = allow.set
        self.addCleanup(allow.set)
        return entered, allow

    async def drain(self, c):
        if c.run_task:
            await asyncio.wait_for(asyncio.shield(c.run_task), 4)
        return c.last_result


class RuntimeContextIsolationTests(DesktopCase):
    async def test_context_owns_core_logs_roi_and_notifications(self):
        self.assertIs(self.manager.get("A"), self.a)
        for attr in ("core", "events", "logs", "monitor"):
            self.assertIsNot(getattr(self.a, attr), getattr(self.b, attr))
        self.a.current_task = "one"
        self.a.events.log_output.emit("info", "A log")
        self.b.events.log_output.emit("info", "B log")
        self.assertEqual(self.a.logs.entries[0].task_id, "one")
        self.a.events.log_clear_requested.emit()
        self.assertEqual(len(self.a.logs.entries), 0)
        self.assertEqual("B log", self.b.logs.entries[0].text)
        self.a.monitor.update_frame("image")
        self.a.events.monitor_recognition_roi.emit({"box": [1, 2, 3, 4]})
        self.assertIsNone(self.b.monitor.latest_roi)
        self.assertIsNone(self.b.monitor.latest_frame)
        assert self.a.monitor.latest_roi is not None
        self.assertEqual([1, 2, 3, 4], self.a.monitor.latest_roi["box"])

    async def test_wrong_config_or_stale_answer_never_approves_another_request(self):
        self.assertTrue(await self.manager.start("A"))
        a = await asyncio.wait_for(self.prompts.get(), 1)
        self.assertTrue(await self.manager.start("B"))
        for key in ("config_id", "run_id", "request_id"):
            self.assertFalse(self.manager.answer({**a, key: "other"}, True))
        self.assertTrue(self.prompts.empty())
        await self.manager.stop("A")
        b = await asyncio.wait_for(self.prompts.get(), 1)
        self.assertEqual("B", b["config_id"])
        self.assertFalse(self.manager.answer(a, True))
        self.assertTrue(self.manager.answer(b, True))
        self.assertFalse(self.manager.answer(b, True))
        self.assertEqual((await self.drain(self.a)).outcome, Outcome.CANCELLED)
        self.assertTrue((await self.drain(self.b)).ok)
        self.native.run_task.assert_not_called()
        self.other.run_task.assert_called_once()
        self.assertTrue(await self.manager.start("A"))
        new = await asyncio.wait_for(self.prompts.get(), 1)
        self.assertFalse(self.manager.answer(a, True))
        self.assertTrue(self.manager.answer(new, False))
        self.assertEqual("RESOURCE_REJECTED", (await self.drain(self.a)).code)

    async def test_no_prompt_does_not_hang_or_autorun(self):
        self.manager.prompt = None
        await self.manager.start("A")
        self.assertEqual("NEEDS_CONFIRMATION", (await self.drain(self.a)).code)
        self.native.run_task.assert_not_called()

    async def test_activation_forwards_only_bound_events_and_replays_target_state(self):
        coordinator = ServiceCoordinator.__new__(ServiceCoordinator)
        coordinator._instances = self.manager
        coordinator._view_signals = self.signals
        self.a._state(RuntimeState.RUNNING)
        self.b._state(RuntimeState.STOPPING)
        states, logs = [], []
        runtime = RuntimeFacade(lambda: coordinator._active_runtime_context, self.manager)
        binding = RuntimeLogBinding(runtime, self.signals)
        binding.added.connect(lambda entry: logs.append(entry.text))
        coordinator._activate_runtime_context("A")
        states.append(self.manager.snapshot("A").phase)
        self.a.events.log_output.emit("INFO", "a")
        coordinator._activate_runtime_context("B")
        states.append(self.manager.snapshot("B").phase)
        self.a.events.log_output.emit("INFO", "hidden")
        self.b.events.log_output.emit("INFO", "b")
        self.app.processEvents()
        self.assertEqual([RuntimeState.RUNNING, RuntimeState.STOPPING], states)
        self.assertEqual(["a", "b"], logs)
        self.assertEqual("hidden", self.a.logs.entries[-1].text)

    async def test_event_from_wrong_id_or_run_is_ignored(self):
        self.a.receive(
            Event("log", "B", None, 1, None, {"text": "stale", "level": "INFO"})
        )
        self.a.receive(
            Event("log", "A", "old", 1, None, {"text": "stale", "level": "INFO"})
        )
        self.assertFalse(self.a.logs.entries)


class RuntimeContextLifecycleTests(DesktopCase):
    async def test_two_configuration_runs_and_stop_only_b(self):
        self.trust_both()
        entered, allow = self.block(self.native)
        entered_b, _ = self.block(self.other)
        states = []
        self.signals.runtime_state_changed.connect(lambda k, s: states.append((k, s)))
        self.assertEqual(
            [True, True],
            await asyncio.gather(self.manager.start("A"), self.manager.start("B")),
        )
        await self.wait_for(entered)
        await self.wait_for(entered_b)
        self.assertEqual(self.manager.running(), ["A", "B"])
        self.assertFalse(await self.manager.start("A"))
        self.assertTrue(await self.manager.stop("B"))
        self.assertEqual(Outcome.CANCELLED, (await self.drain(self.b)).outcome)
        self.assertTrue(self.a.is_running)
        self.assertEqual("T", self.a.current_task)
        self.assertEqual("running", self.a.statuses["T"])
        allow.set()
        self.assertTrue((await self.drain(self.a)).ok)
        self.assertIn(("A", "running"), states)
        self.assertIn(("B", "stopping"), states)
        self.assertEqual(self.manager.running(), [])
        self.assertEqual({}, self.a.statuses)
        self.native.request_stop.assert_not_called()
        self.other.request_stop.assert_called_once()
        self.native.release.assert_called_once()

    async def test_restart_waits_for_cleanup_and_stays_on_selected_configuration(self):
        from app.desktop.contracts import EditorTarget

        self.trust_both()
        entered, _ = self.block(self.native)
        current = self.a
        runtime = RuntimeFacade(lambda: current, self.manager)
        self.assertTrue(await runtime.request_start("A"))
        await self.wait_for(entered)
        original = self.a.run_task
        assert original is not None
        restart = runtime.restart(EditorTarget("A", 1))
        current = self.b
        self.assertTrue(await asyncio.wait_for(restart, 4))
        self.assertTrue(original.done())
        self.assertTrue((await self.drain(self.a)).ok)
        calls = [
            name
            for name, _, _ in self.native.method_calls
            if name in ("run_task", "request_stop", "release")
        ]
        self.assertEqual(
            calls, ["run_task", "request_stop", "release", "run_task", "release"]
        )
        self.other.run_task.assert_not_called()

    async def test_single_instance_mode_rejects_simultaneous_other_entry(self):
        self.multi = False
        ok = await asyncio.gather(self.manager.start("A"), self.manager.start("B"))
        self.assertEqual([True, False], ok)
        self.assertEqual(["A"], self.manager.running())
        await self.manager.stop_all()
        self.assertEqual([], self.manager.running())

    async def test_other_host_lock_does_not_clear_logs_activate_or_touch_device(self):
        self.a.logs.append("INFO", "old")
        with self.repo.execution("A"):
            self.assertFalse(
                await self.manager.start("A", clear_logs=True, activate_ui=True)
            )
        self.assertFalse(self.active)
        self.assertFalse(self.prompts.qsize())
        self.assertIn("old", [item.text for item in self.a.logs.entries])
        self.native.begin_run.assert_not_called()
        assert self.a.last_result is not None
        self.assertEqual("CONFIG_BUSY", self.a.last_result.code)

    async def test_run_button_binds_at_click_and_clears_only_after_acceptance(self):
        from app.desktop.facade.runtime_facade import RuntimeFacade
        from app.presentation.task.run_controls import RunControlsViewModel

        self.trust_both()
        current = self.a
        runtime = RuntimeFacade(lambda: current, self.manager)
        controls = RunControlsViewModel(runtime, self.signals)
        controls.bind()
        self.a.logs.append("INFO", "old")
        self.b.logs.append("INFO", "untouched")
        with self.repo.execution("A"):
            rejected = controls.click()
            assert rejected is not None
            self.assertFalse(await rejected)
            self.assertIn("old", [entry.text for entry in self.a.logs.entries])

        entered, _ = self.block(self.native)
        start = controls.click()
        assert start is not None
        current = self.b
        self.assertTrue(await start)
        await self.wait_for(entered)
        self.assertNotIn("old", [entry.text for entry in self.a.logs.entries])
        current = self.a
        self.signals.config_changed.emit("A")
        stop = controls.click()
        assert stop is not None
        current = self.b
        self.assertTrue(await stop)
        self.assertEqual(Outcome.CANCELLED, (await self.drain(self.a)).outcome)
        self.assertEqual(["untouched"], [entry.text for entry in self.b.logs.entries])
        self.other.begin_run.assert_not_called()

    async def test_failure_is_reported_once_without_repeat_on_cleanup(self):
        self.trust_both()
        self.native.load_resource.return_value = False
        await self.manager.start("A")
        result = await self.drain(self.a)
        self.assertFalse(result.ok)
        self.assertEqual(RuntimeState.FAILED, self.a.state)
        self.assertEqual(1, sum(result.code in x.text for x in self.a.logs.entries))
        self.assertTrue(self.a.reusable)
        self.assertTrue(await self.manager.start("A"))
        await self.drain(self.a)

    async def test_stop_during_controller_initialization_is_idempotent(self):
        self.trust_both()
        entered, release = threading.Event(), threading.Event()

        def slow(*args):
            entered.set()
            release.wait(3)
            return True

        self.native.connect_custom_controller.side_effect = slow
        await self.manager.start("A")
        await self.wait_for(entered)
        await asyncio.wait_for(asyncio.gather(self.a.stop(), self.a.stop()), 0.5)
        self.native.release.assert_not_called()
        self.assertEqual(RuntimeState.STOPPING, self.manager.snapshot("A").phase)
        release.set()
        self.assertEqual(Outcome.CANCELLED, (await self.drain(self.a)).outcome)
        self.native.run_task.assert_not_called()
        self.assertLessEqual(self.native.request_stop.call_count, 1)
        self.assertFalse(self.a.is_running)

    async def test_all_stop_and_deadline_do_not_cancel_slow_cleanup(self):
        self.trust_both()
        a, _ = self.block(self.native)
        b, _ = self.block(self.other)
        release = threading.Event()
        self.native.release.side_effect = lambda **_: release.wait(4)
        for key in ("A", "B"):
            await self.manager.start(key)
        await self.wait_for(a)
        await self.wait_for(b)
        try:
            pending = await self.manager.close(timeout=0.5)
            self.assertEqual(["A"], pending)
            self.assertFalse(self.a.closed)
            self.assertTrue(self.b.closed)
            self.other.request_stop.assert_called_once()
            self.assertFalse(await self.manager.start("B"))
            self.assertEqual("CONFIG_BUSY", (await self.core.run()).code)
        finally:
            release.set()
        self.assertEqual([], await self.manager.close())
        self.assertEqual([], await self.manager.close())
        self.native.release.assert_called_once()

    async def test_stop_all_failure_does_not_prevent_another_stop(self):
        for key in ("A", "B"):
            await self.manager.start(key)
        with patch.object(self.a, "stop", AsyncMock(side_effect=ValueError)):
            pending = await self.manager.stop_all(timeout=0.35)
        self.assertEqual(["A"], pending)
        self.assertFalse(self.b.is_running)
        await self.a.stop()
        await self.drain(self.a)


class RuntimePreviewTests(DesktopCase):
    async def test_manual_preview_reused_and_auto_subscription_closed_on_completion(
        self,
    ):
        from app.view.monitor import MonitorSession

        self.trust_both()
        ready, finish = self.block(self.native)
        manual = await self.a.subscribe(auto=False)
        frame = await asyncio.wait_for(manual.next_frame(), 1)
        self.assertEqual(frame.size, (12, 8))
        self.assertTrue(self.manager.in_use("A"))
        self.assertFalse(self.a.is_running)
        await self.manager.start("A")
        await self.wait_for(ready)
        seen = asyncio.Event()
        session = MonitorSession(
            self._preview(), on_frame=lambda image: seen.set(), on_ended=Mock()
        )
        await session.start(auto=True)
        await asyncio.wait_for(seen.wait(), 1)
        finish.set()
        await self.drain(self.a)
        await session.stop()
        self.native.connect_custom_controller.assert_called_once()
        self.native.deactivate_controller.assert_not_called()
        self.assertFalse(manual.closed)
        self.assertEqual(frame.connection_id, (await manual.next_frame()).connection_id)
        await self.a.unsubscribe(manual)
        self.assertFalse(self.a.monitoring)
        self.native.deactivate_controller.assert_called_once()
        with self.assertRaisesRegex(CoreError, "STALE_CONNECTION"):
            await self.a.subscribe(auto=True)
        with self.assertRaisesRegex(CoreError, "STALE_CONNECTION"):
            await self.a.core.monitor(connection_id=frame.connection_id)
        self.native.connect_custom_controller.assert_called_once()

    def _preview(self):
        from app.desktop.facade.runtime_facade import RuntimeFacade

        return RuntimeFacade(lambda: self.a, self.manager).preview()

    async def test_delete_conflict_check_includes_preview_and_cli_lock(self):
        coord = ServiceCoordinator.__new__(ServiceCoordinator)
        coord._instances = self.manager
        coord._view_signals = self.signals
        coord._config_service = Mock()
        coord._options = Mock()
        from app.core.config.locks import ConfigBusy

        coord._config_service.delete_config.side_effect = ConfigBusy("A")
        self.assertFalse(coord.delete_config("A"))
        coord._config_service.delete_config.reset_mock()
        sub = await self.a.subscribe(auto=False)
        self.assertFalse(coord.delete_config("A"))
        coord._config_service.delete_config.assert_not_called()
        coord._options.forget.assert_not_called()
        await self.a.unsubscribe(sub)
        coord._config_service.delete_config.side_effect = None
        coord._config_service.delete_config.return_value = True
        self.assertTrue(coord.delete_config("A"))
        coord._options.forget.assert_called_once_with("A")
        self.assertTrue(self.a.retired)

    async def test_missing_target_does_not_switch_or_create_an_instance(self):
        self.assertFalse(await self.manager.start("missing", activate_ui=True))
        self.assertEqual([], self.active)
        self.assertFalse(self.manager.in_use("missing"))

    async def test_selected_target_resets_only_in_gui_and_requires_second_start(self):
        self.trust_both()

        def damage(config):
            config.tasks[0].task_option["controller_type"] = "removed"
            return True

        self.repo.update("A", damage)
        path = self.repo.config_path("A")
        before = path.read_bytes()
        self.assertEqual((await self.core.run()).code, "INVALID_CONTROLLER")
        self.assertEqual(before, path.read_bytes())
        hints = []
        self.a.events.controller_setup_hint_requested.connect(hints.append)
        self.assertTrue(await self.manager.start("A"))
        self.assertEqual((await self.drain(self.a)).code, "SELECTION_RESET")
        self.native.run_task.assert_not_called()
        self.assertEqual(["A"], self.refreshed)
        self.assertEqual("removed", hints[0]["controller_name"])
        self.assertEqual(
            "Offline",
            next(
                t for t in self.repo.get("A").tasks if t.item_id == "Controller"
            ).task_option["controller_type"],
        )
        self.assertTrue(await self.manager.start("A"))
        self.assertTrue((await self.drain(self.a)).ok)

    async def test_bad_pipeline_checked_only_in_desktop_loader(self):
        self.trust_both()
        path = self.root / "bundle A/res/pipeline"
        path.mkdir()
        (path / "a.json").write_text('{"bad":1,"bad":2}')
        self.assertTrue(await self.manager.start("A"))
        self.assertEqual("PIPELINE_CHECK_FAILED", (await self.drain(self.a)).code)
        self.native.load_resource.assert_not_called()
        self.assertTrue((await self.core.run()).ok)
        self.native.load_resource.assert_called_once()

    async def test_legacy_task_ids_are_persisted_by_desktop_before_counting_success(
        self,
    ):
        from app.core.run_rule import STATE_KEY, default_run_rule_config

        self.trust_both()
        raw = self.repo.load_config("A")
        task = raw["tasks"][-1]
        task.pop("item_id")
        task["extra"] = "preserved"
        task["task_option"]["_speedrun_config"] = {
            **default_run_rule_config(),
            "enabled": True,
        }
        self.repo.save_config("A", raw)
        before = self.repo.config_path("A").read_bytes()
        self.assertEqual("INVALID_TASK_ID", (await self.core.run()).code)
        self.assertEqual(before, self.repo.config_path("A").read_bytes())
        self.native.run_task.assert_not_called()

        self.assertTrue(await self.manager.start("A"))
        result = await self.drain(self.a)
        self.assertTrue(result.ok, result)
        saved = next(
            t for t in self.repo.load_config("A")["tasks"] if t["name"] == "Daily"
        )
        self.assertEqual(saved["item_id"], result.tasks[0].task_id)
        self.assertEqual("preserved", saved["extra"])
        self.assertIn(STATE_KEY, saved["task_option"])
        self.assertEqual(Outcome.SKIPPED, (await self.core.run()).outcome)
        self.native.run_task.assert_called_once()

    async def test_desktop_skips_pipeline_checks_for_builtin_only_execution_plan(self):
        from app.core.item import TaskItem
        from test_cli import wait

        path = self.root / "bundle A/res/pipeline"
        path.mkdir()
        (path / "a.json").write_text('{"bad":1,"bad":2}')
        for start in (None, "W"):
            with self.subTest(start_from=start):
                task: dict[str, object] = {"name": "Daily", "entry": "Entry"}
                if start is None:
                    task["controller"] = ["Android"]
                write_case(
                    self.root,
                    tasks=[TaskItem("Daily", "T", True, {}), wait(0)],
                    interface={"task": [task]},
                )
                self.assertTrue(await self.manager.start("A", start_task_id=start))
                result = await self.drain(self.a)
                self.assertTrue(result.ok, result)
                self.assertEqual(["W"], [t.task_id for t in result.tasks])
        self.native.load_resource.assert_not_called()

    async def test_stale_task_logs_its_reason_without_a_device_for_builtins(self):
        from test_cli import wait

        from app.core.item import TaskItem

        self.write([TaskItem("Removed", "old", True, {}), wait(0)])
        with patch("app.desktop.preflight.check_resource_pipeline") as check:
            self.assertTrue(await self.manager.start("A"))
            result = await self.drain(self.a)
        self.assertEqual(Outcome.SUCCEEDED, result.outcome)
        check.assert_not_called()
        self.native.load_resource.assert_not_called()
        self.native.connect_custom_controller.assert_not_called()
        errors = [e.text for e in self.a.logs.entries if e.level == "ERROR"]
        self.assertEqual(1, len(errors))
        self.assertIn("Removed", errors[0])
        self.assertNotIn("Skipped by run rule", errors[0])

    async def test_manual_and_background_logs_stay_with_their_run(self):
        self.trust_both()
        self.a.logs.append("INFO", "old")
        self.b.logs.append("INFO", "untouched")
        self.assertTrue(
            await self.manager.start("A", clear_logs=True, activate_ui=True)
        )
        self.assertTrue((await self.drain(self.a)).ok)
        self.assertEqual(["A"], self.active)
        self.assertNotIn("old", [item.text for item in self.a.logs.entries])
        self.assertEqual("untouched", self.b.logs.entries[0].text)

    async def test_snapshot_does_not_create_foreign_context_or_change_state(self):
        self.manager.snapshot("unknown")
        self.assertNotIn("unknown", self.manager._contexts)
        self.assertEqual(RuntimeState.IDLE, self.a.state)
        self.assertFalse(self.a.is_running)

    async def test_rejections_preserve_reason_and_do_not_duplicate_notifications(self):
        self.assertEqual("missing", (await self.manager.start_result("missing")).reason)
        with self.repo.execution("A"):
            result = await self.manager.start_result("A")
        self.assertEqual("CONFIG_BUSY", result.reason)
        self.assertTrue(result.notified)
        await self.drain(self.a)
        self.assertTrue(await self.manager.start("A"))
        self.multi = False
        self.assertEqual("running", (await self.manager.start_result("A")).reason)
        self.assertEqual("single_instance", (await self.manager.start_result("B")).reason)
        await self.manager.close()
        self.assertEqual("closing", (await self.manager.start_result("B")).reason)

    async def test_native_cleanup_failure_blocks_only_this_instance(self):
        self.trust_both()
        self.native.release.side_effect = RuntimeError("release failed")
        self.assertTrue(await self.manager.start("A"))
        result = await self.drain(self.a)
        self.assertTrue(result.cleanup_errors)
        self.assertEqual("restart_required", self.manager.snapshot("A").unavailable)
        self.assertFalse(await self.manager.start("A"))
        with self.assertRaises(CoreError):
            await self.a.subscribe(auto=False)
        self.assertTrue(await self.manager.start("B"))
        await self.drain(self.b)
