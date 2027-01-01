import asyncio
import threading

from core_case import CoreCase, fake_native
from app.core.model import Outcome, Phase, RunMode
from app.core.item import TaskItem
from app.core.runner.maafw import TaskRunResult as Native


class TaskFlowCancellationTests(CoreCase):
    def setUp(self):
        super().setUp()
        self.write([TaskItem("Daily", str(i), True, {}) for i in range(3)])

    async def test_cancelled_result_skips_recovery_and_next_tasks(self):
        self.native.run_task.return_value = Native.CANCELLED
        result = await self.core.run()
        self.assertEqual(Outcome.CANCELLED, result.outcome)
        self.assertEqual([Outcome.CANCELLED], [t.outcome for t in result.tasks])
        self.native.run_task.assert_called_once()
        self.native.has_cached_image_error.assert_not_called()
        self.assertEqual(
            [Outcome.CANCELLED], [e["outcome"] for e in self.data("run_summary")]
        )

    async def test_natural_success_while_stopping_is_cancelled_but_retains_native_status(
        self,
    ):
        for raw in (Native.SUCCEEDED, Native.FAILED):
            with self.subTest(raw=raw):
                entered = threading.Event()
                release = threading.Event()

                def submit(*_):
                    entered.set()
                    release.wait(3)
                    return raw

                self.native.reset_mock()
                self.native.run_task.side_effect = submit
                self.native.request_stop.side_effect = release.set
                job = asyncio.create_task(self.core.run())
                await self.wait_for(entered)
                first, second = await asyncio.gather(self.core.stop(), self.core.stop())
                self.assertIs(first, second)
                self.assertIs(await job, first)
                assert first is not None
                self.assertEqual(Outcome.CANCELLED, first.outcome)
                self.assertEqual(raw.value, first.tasks[0].native_outcome)
                self.assertEqual(Outcome.CANCELLED, first.tasks[0].outcome)
                self.native.request_stop.assert_called_once()
                self.native.release.assert_called_once()
                self.native.has_cached_image_error.assert_not_called()

    async def test_regular_failure_continues_and_is_not_overwritten_by_success(self):
        self.native.run_task.side_effect = [
            Native.SUCCEEDED,
            Native.FAILED,
            Native.SUCCEEDED,
        ]
        result = await self.core.run()
        self.assertEqual(
            [Outcome.SUCCEEDED, Outcome.FAILED, Outcome.SUCCEEDED],
            [t.outcome for t in result.tasks],
        )
        self.assertEqual(Outcome.FAILED, result.outcome)
        self.assertEqual("TASK_FAILED", result.code)
        self.native.has_cached_image_error.assert_called_once()

    async def test_recovery_once_on_current_controller_signal(self):
        self.native.has_cached_image_error.return_value = True
        self.native.run_task.side_effect = [Native.FAILED, Native.CANCELLED]
        result = await self.core.run()
        self.assertEqual(Outcome.CANCELLED, result.outcome)
        self.assertEqual(2, self.native.run_task.call_count)
        self.assertEqual(2, self.native.start_agents.call_count)
        self.assertEqual(2, self.native.load_resource.call_count)
        self.assertEqual(2, self.native.connect_custom_controller.call_count)
        self.assertEqual(1, len(self.data("task_started")))
        self.assertEqual(1, len(self.data("task_finished")))

    async def test_abort_is_failure_even_when_native_succeeds(self):
        def submit(*args):
            self.native.aborted = self.native.run_task.call_count == 1
            return Native.SUCCEEDED

        self.native.run_task.side_effect = submit
        result = await self.core.run()
        self.assertEqual(Outcome.FAILED, result.outcome)
        self.assertEqual("ABORT", result.tasks[0].code)
        self.assertEqual(3, len(result.tasks))

    async def test_prior_failure_and_later_cancellation_are_both_retained(self):
        self.native.run_task.side_effect = [Native.FAILED, Native.CANCELLED]
        result = await self.core.run()
        self.assertEqual(Outcome.FAILED, result.outcome)
        self.assertTrue(result.stop_requested)
        self.assertEqual(2, len(result.tasks))

    async def test_success_runs_all_items_and_releases_without_stop(self):
        result = await self.core.run()
        self.assertEqual(Outcome.SUCCEEDED, result.outcome)
        self.assertEqual(3, len(result.tasks))
        self.assertEqual(
            [Phase.STARTING, Phase.RUNNING, Phase.FINISHING],
            [e["phase"] for e in self.data("phase")],
        )
        self.assertEqual(Phase.IDLE, self.core.status().phase)
        self.native.request_stop.assert_not_called()
        self.assertEqual(
            list(range(1, len(self.events) + 1)), [e.seq for e in self.events]
        )

    async def test_stop_before_first_timeslice_cannot_submit(self):
        running = asyncio.create_task(self.core.run())
        await asyncio.sleep(0)
        await self.core.stop()
        self.assertEqual(Outcome.CANCELLED, (await running).outcome)
        self.native.run_task.assert_not_called()

    async def test_rejected_native_run_does_not_replace_the_previous_callback(self):
        previous = self.native.callback = object()
        self.native.begin_run.side_effect = RuntimeError("previous run not released")
        result = await self.core.run()
        self.assertEqual("EXECUTION_FAILED", result.code)
        self.assertIs(self.native.callback, previous)
        self.native.release.assert_not_called()

    async def test_cancelling_waiter_keeps_lock_until_cleanup(self):
        entered, release = threading.Event(), threading.Event()
        self.native.run_task.side_effect = lambda *_: (
            entered.set(),
            release.wait(4),
            Native.CANCELLED,
        )[-1]
        posted = threading.Event()
        self.native.request_stop.side_effect = posted.set
        task = asyncio.create_task(self.core.run())
        await self.wait_for(entered)
        task.cancel()
        await self.wait_for(posted)
        try:
            task.cancel()
            self.assertEqual("CONFIG_BUSY", (await self.make_core().run()).code)
            self.assertFalse(task.done())
        finally:
            release.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.native.release.assert_called_once()
        with self.repo.execution("A"):
            pass

    async def test_cancellation_after_operation_clears_current_run(self):
        waiter = asyncio.create_task(self.core.run())
        await asyncio.sleep(0)
        # Cancel after _execute clears _operation, before the waiter resumes.
        assert self.core._operation is not None
        self.core._operation.add_done_callback(lambda _: waiter.cancel())
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        self.assertEqual(Outcome.SUCCEEDED, (await self.core.run()).outcome)

    async def test_saturated_task_pool_can_stop_both_and_blocking_cleanup_cannot_delay_other(
        self,
    ):
        self.write(key="B")
        second = fake_native()
        b = self.make_core("B", native=second)
        natives = [self.native, second]
        entered = [threading.Event(), threading.Event()]
        posted = [threading.Event(), threading.Event()]
        stall = threading.Event()
        for index, fw in enumerate(natives):

            def wait(*args, i=index):
                entered[i].set()
                posted[i].wait(4)
                return Native.CANCELLED

            fw.run_task.side_effect = wait
            fw.request_stop.side_effect = posted[index].set
        self.native.wait_stopped.side_effect = lambda: stall.wait(4)
        jobs = [asyncio.create_task(c.run()) for c in (self.core, b)]
        await asyncio.gather(*(self.wait_for(flag) for flag in entered))
        first_stop = asyncio.create_task(self.core.stop())
        try:
            await self.wait_for(posted[0])
            await asyncio.wait_for(b.stop(), 2)
            self.assertTrue(posted[1].is_set())
            self.assertFalse(first_stop.done())
            self.assertEqual(
                "CONFIG_BUSY", (await self.make_core().run(RunMode(task_id="0"))).code
            )
        finally:
            stall.set()
        await first_stop
        self.assertTrue(
            all(t.outcome == Outcome.CANCELLED for t in await asyncio.gather(*jobs))
        )
