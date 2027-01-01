"""GUI timing, delivery and after-run actions never own the execution lock."""

import asyncio
import sys
from dataclasses import replace
from unittest.mock import Mock, patch

from core_case import write_case
from test_runtime_context import DesktopCase

from app.common.config import cfg
from app.common.constants import POST_ACTION
from app.core.device.targets import target_lock
from app.core.item import TaskItem
from app.core.model import (
    CoreError,
    Event,
    Outcome,
    Phase,
    RunMode,
    RunResult,
    TaskResult,
)
from app.core.runner.maafw import TaskRunResult as Native
from app.desktop.contracts import RuntimeState
from app.desktop.notifications import RunNotifications, Timing
from app.desktop.post_actions import PostActionHandler
from app.utils.notice_settings import CHANNELS


def event(kind, **data):
    return Event(kind, "A", "run", 1, "task", data)


class NotificationTests(DesktopCase):
    def enable(self, timings, screenshots=True):
        real = cfg.get

        def read(item):
            if item is cfg.notice_send_screenshot:
                return screenshots
            if item is cfg.Notice_Webhook_url:
                return "https://test.invalid"
            if item is cfg.Notice_Webhook_token:
                return ""
            for channel in CHANNELS:
                if item is channel.status:
                    return channel.name == "Webhook"
            for timing in Timing:
                if item is timing.item:
                    return timing in timings
            return real(item)

        return patch.object(cfg, "get", side_effect=read)

    async def test_custom_notification_is_independent_of_timing_and_automatic_screenshot(
        self,
    ):
        write_case(
            self.root,
            "A",
            tasks=[
                TaskItem(
                    "BuiltinExternalNotification",
                    "N",
                    True,
                    {
                        "include_screenshot": {"value": "Yes"},
                        "external_notice": {"value": {"text": "*custom*"}},
                    },
                    "builtin",
                    "external_notification",
                ),
                TaskItem("Daily", "T", True, {}),
            ],
        )
        with self.enable([], screenshots=False):
            self.assertTrue(await self.manager.start("A"))
        result = await self.drain(self.a)
        self.assertTrue(result.ok)
        self.assertEqual(2, len(result.tasks))
        self.broadcast.assert_called_once()
        args = self.broadcast.call_args
        channels, payload = args.args
        self.assertIn(r"\*custom\*", payload.markdown_body)
        self.assertEqual(("Webhook",), tuple(t.channel.name for t in channels))
        self.assertTrue(payload.image_bytes.startswith(b"\x89PNG"))
        self.assertEqual(2, self.native.screencap_test.call_count)
        # Re-reading logs and re-rendering a different configuration is side-effect free.
        self.assertTrue(self.a.logs.entries)
        self.manager.get("B")
        self.manager.get("A")
        self.broadcast.assert_called_once()

    async def test_delivery_failure_is_not_task_failure(self):
        self.trust_both()
        self.broadcast.side_effect = ValueError("channel")
        with self.enable([Timing.WHEN_TASK_SUCCESS, Timing.WHEN_POST_TASK]):
            self.assertTrue(await self.manager.start("A"))
        result = await self.drain(self.a)
        self.assertTrue(result.ok)
        self.assertEqual(2, self.broadcast.call_count)
        self.assertEqual(3, self.native.screencap_test.call_count)

    async def test_only_requested_outcomes_take_images(self):
        self.trust_both()
        with self.enable([Timing.WHEN_TASK_FAILED]):
            await self.manager.start("A")
        self.assertTrue((await self.drain(self.a)).ok)
        self.native.screencap_test.assert_called_once()
        self.broadcast.assert_not_called()

    async def test_completed_flow_summarizes_failed_tasks_in_log_and_notice(self):
        self.write(
            [TaskItem(name, name, True, {}) for name in ("Guardian", "Daily", "Exit")],
            interface={
                "task": [
                    {"name": "Guardian", "entry": "Map", "label": "维系者行动"},
                    {"name": "Daily", "entry": "Claim"},
                    {"name": "Exit", "entry": "Close"},
                ]
            },
        )
        self.native.run_task.side_effect = [
            Native.FAILED,
            Native.FAILED,
            Native.SUCCEEDED,
        ]
        with self.enable([Timing.WHEN_POST_TASK]):
            await self.manager.start("A")
        result = await self.drain(self.a)
        self.assertTrue(result.completed_all_tasks)
        self.assertFalse(result.ok)
        self.assertEqual(RuntimeState.IDLE, self.a.state)
        summary = self.a.logs.entries[-1]
        self.assertEqual("WARNING", summary.level)
        self.assertEqual(
            "Task flow completed · 2 failed (维系者行动, Daily)", summary.text
        )
        self.broadcast.assert_called_once()
        payload = self.broadcast.call_args.args[1]
        self.assertEqual(f"[测试 A] {summary.text}", payload.title)
        self.assertIn(summary.text, payload.plain_text)

    async def test_manual_stop_after_failure_keeps_task_error_without_end_notice(self):
        self.write([TaskItem("Daily", key, True, {}) for key in ("one", "two")])
        entered, _ = self.block(self.native)
        blocked = self.native.run_task.side_effect
        assert callable(blocked)
        self.native.run_task.side_effect = lambda *args: (
            Native.FAILED if self.native.run_task.call_count == 1 else blocked(*args)
        )
        with self.enable([Timing.WHEN_POST_TASK]):
            await self.manager.start("A")
        await self.wait_for(entered)
        await self.manager.stop("A")
        result = await self.drain(self.a)
        self.assertEqual(
            [Outcome.FAILED, Outcome.CANCELLED], [t.outcome for t in result.tasks]
        )
        self.assertTrue(result.stop_requested)
        self.assertEqual(RuntimeState.IDLE, self.a.state)
        self.assertTrue(
            any(e.level == "ERROR" and e.task_id == "one" for e in self.a.logs.entries)
        )
        summary = self.a.logs.entries[-1]
        self.assertEqual(("INFO", "Task Flow Stopped"), (summary.level, summary.text))
        self.broadcast.assert_not_called()

    async def test_fatal_error_in_last_task_still_fails_flow(self):
        self.write([TaskItem("Daily", key, True, {}) for key in ("one", "two")])
        self.native.run_task.side_effect = [Native.FAILED, CoreError("AGENT_EXITED")]
        with self.enable([Timing.WHEN_POST_TASK]):
            await self.manager.start("A")
        result = await self.drain(self.a)
        self.assertFalse(result.completed_all_tasks)
        self.assertEqual("AGENT_EXITED", result.code)
        self.assertEqual(RuntimeState.FAILED, self.a.state)
        summary = self.a.logs.entries[-1]
        self.assertEqual(("ERROR", "Task Flow Failed"), (summary.level, summary.text))
        self.assertEqual(
            "[测试 A] Task Flow Failed", self.broadcast.call_args.args[1].title
        )

    async def test_hourly_reminder_repeats_until_stopped_and_never_controls_tasks(self):
        messages = []
        with self.enable([Timing.WHEN_TASK_TIMEOUT]):
            notices = RunNotifications(
                "A", False, lambda level, text: messages.append(text)
            )
        loop = asyncio.get_running_loop()
        timeouts = []

        def schedule(delay, fn, *args):
            handle = Mock()
            timeouts.append((delay, fn, args, handle))
            return handle

        with patch.object(loop, "call_later", side_effect=schedule):
            notices.consume(
                event("task_started", entry="Entry", name="Daily", started_at=10)
            )
            self.assertEqual(3600, timeouts[0][0])
            for i in range(2):
                _, fn, args, _ = timeouts[i]
                with patch(
                    "app.desktop.notifications.time.monotonic",
                    return_value=10 + 3600 * (i + 1),
                ):
                    fn(*args)
            self.assertEqual(2, len(messages))
            self.assertEqual(2, self.broadcast.call_count)
            notices.consume(event("phase", phase=Phase.STOPPING))
            timeouts[-1][-1].cancel.assert_called_once()
            self.assertIsNone(notices.timer)
            single = RunNotifications("A", True, Mock())
            single.consume(
                event("task_started", entry="Entry", name="Daily", started_at=10)
            )
            self.assertIsNone(single.timer)


class PostActionTests(DesktopCase):
    def setUp(self):
        super().setUp()
        self.stopped = asyncio.Event()
        self.log = Mock()
        self.handler = PostActionHandler(self.manager, self.log, self.stopped)
        self.settings = {
            "close_controller": True,
            "run_program": True,
            "run_other": True,
            "target_config": "B",
            "close_software": True,
            "shutdown": True,
        }
        self.result = RunResult(
            "A",
            "run",
            RunMode(),
            Outcome.SUCCEEDED,
            (TaskResult("T", "name", Outcome.SUCCEEDED),),
            True,
            4,
            device={"platform": "win32", "identity": "window:123"},
        )
        self.exit_signal = self.enterContext(
            patch("app.desktop.post_actions.signalBus")
        )
        self.shutdown = self.enterContext(patch("app.desktop.post_actions._shutdown"))
        self.close_device = self.enterContext(
            patch("app.desktop.post_actions.close_target", return_value=lambda: False)
        )
        self.enterContext(patch("app.desktop.post_actions.send_thread"))

    async def test_order_and_priority_and_exactly_three_seconds(self):
        seq = []

        async def close(target):
            self.assertIs(target, self.result.device)
            seq.append("close")

        async def program(settings):
            seq.append("program")

        async def delay(seconds):
            self.assertEqual(0.5, seconds)
            seq.append("delay")
            return False

        self.handler._close = close
        self.handler._program = program
        self.handler._delay = delay
        target = await self.handler.run(self.settings, self.result, 3)
        self.assertEqual("B", target)
        self.assertEqual(["close", "program", "delay"], seq)
        self.exit_signal.desktop_exit_requested.emit.assert_not_called()
        self.shutdown.assert_not_called()

    async def test_always_run_never_overrides_safety_guards(self):
        cases = [
            (self.result, 2.99),
            (replace(self.result, started=False), 9),
            (replace(self.result, mode=RunMode(task_id="task")), 9),
            (replace(self.result, tasks=()), 9),
            (replace(self.result, stop_requested=True), 9),
            (replace(self.result, outcome=Outcome.CANCELLED), 9),
            (replace(self.result, cleanup_errors=("RELEASE_FAILED",)), 9),
        ]
        for result, elapsed in cases:
            await self.handler.run(
                {"always_run": True, "shutdown": True}, result, elapsed
            )
        await self.handler.run({"shutdown": True, "none": True}, self.result, 8)
        failed = replace(self.result, outcome=Outcome.FAILED)
        await self.handler.run({"shutdown": True}, failed, 8)
        self.shutdown.assert_not_called()
        await self.handler.run({"always_run": True, "shutdown": True}, failed, 8)
        self.shutdown.assert_called_once()

    async def test_device_reacquired_by_monitor_prevents_closing_that_window(self):
        with target_lock("window:123"):
            await self.handler.run({"close_controller": True}, self.result, 4)
        self.close_device.assert_not_called()
        self.log.assert_called_once()
        await self.handler.run({"close_controller": True}, self.result, 4)
        self.close_device.assert_called_once_with(self.result.device)

    async def test_shared_action_skips_preview_or_cli_and_never_fires_twice(self):
        settings = {"close_software": True}
        with self.repo.execution("B"):
            await self.handler.run(settings, self.result, 4)
        sub = await self.b.subscribe(auto=False)
        await self.handler.run(settings, self.result, 4)
        await self.b.unsubscribe(sub)
        self.exit_signal.desktop_exit_requested.emit.assert_not_called()
        await self.handler.run(settings, self.result, 4)
        await self.handler.run(settings, self.result, 4)
        self.exit_signal.desktop_exit_requested.emit.assert_called_once()

    async def test_post_program_waits_and_uses_snapshot_without_holding_lock(self):
        script = self.root / "after.py"
        script.write_text(
            'from pathlib import Path\nPath("done").write_text("ok")\n', encoding="utf8"
        )
        self.trust_both()
        settings = {
            "run_program": True,
            "program_path": sys.executable,
            "program_args": "after.py",
        }

        def add(config):
            config.tasks.append(
                TaskItem("Post-Action", POST_ACTION, True, {"post_action": settings})
            )
            return True

        self.repo.update("A", add)
        started, finish = self.block(self.native)
        orig = PostActionHandler.run

        async def check(handler, fixed, result, elapsed):
            with self.repo.execution("A"):
                self.assertEqual(settings, fixed)
            return await orig(handler, fixed, result, 4)

        with patch.object(PostActionHandler, "run", check):
            await self.manager.start("A")
            await self.wait_for(started)

            def remove(config):
                config.tasks[-1].task_option.clear()
                return True

            self.repo.update("A", remove)
            finish.set()
            self.assertTrue((await self.drain(self.a)).ok)
        self.assertEqual("ok", (self.root / "done").read_text())
