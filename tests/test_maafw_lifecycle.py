from __future__ import annotations

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from app.core.runner.maafw import MaaFW


class _Pending:
    def __init__(self, *, succeeded: bool = True, on_wait=None):
        self.succeeded = succeeded
        self._on_wait = on_wait

    def wait(self):
        if self._on_wait is not None:
            self._on_wait()
        return self


class _Controller:
    def __init__(
        self, *, connected: bool = True, inactive_error: Exception | None = None
    ):
        self._connected = connected
        self._inactive_error = inactive_error
        self.sinks = []
        self.inactive_calls = 0

    def add_sink(self, sink):
        self.sinks.append(sink)

    def post_connection(self):
        return _Pending(succeeded=self._connected)

    def post_inactive(self):
        self.inactive_calls += 1
        if self._inactive_error is not None:
            raise self._inactive_error
        return _Pending()


class MaaFWLifecycleTests(unittest.TestCase):
    @staticmethod
    def _make_runtime() -> MaaFW:
        return MaaFW()

    def test_failed_connection_is_not_published(self):
        runtime = self._make_runtime()
        controller = _Controller(connected=False)

        self.assertFalse(runtime._connect_controller(controller, "failed"))

        self.assertIsNone(runtime.controller)
        self.assertEqual(1, controller.inactive_calls)

    def test_successful_connection_is_published(self):
        runtime = self._make_runtime()
        controller = _Controller()

        self.assertTrue(runtime._connect_controller(controller, "failed"))

        self.assertIs(controller, runtime.controller)
        self.assertEqual(0, controller.inactive_calls)

    def test_successful_connection_replaces_and_deactivates_previous_controller(self):
        runtime = self._make_runtime()
        previous = _Controller()
        controller = _Controller()
        runtime.controller = previous

        self.assertTrue(runtime._connect_controller(controller, "failed"))

        self.assertIs(controller, runtime.controller)
        self.assertEqual(1, previous.inactive_calls)

    def test_failed_previous_deactivation_keeps_previous_controller(self):
        runtime = self._make_runtime()
        previous = _Controller(inactive_error=RuntimeError("inactive failed"))
        controller = _Controller()
        runtime.controller = previous

        self.assertFalse(runtime._connect_controller(controller, "failed"))

        self.assertIs(previous, runtime.controller)
        self.assertEqual(1, previous.inactive_calls)
        self.assertEqual(1, controller.inactive_calls)

    def test_deactivate_controller_clears_current_controller(self):
        runtime = self._make_runtime()
        controller = _Controller()
        runtime.controller = controller

        runtime.deactivate_controller()

        self.assertIsNone(runtime.controller)
        self.assertEqual(1, controller.inactive_calls)

    def test_release_attempts_all_cleanup_after_sink_and_agent_failures(self):
        fw = MaaFW()
        tasker = fw.tasker = Mock(running=False)
        fw._task_sinks = (1, 2, object(), object())
        tasker.remove_context_sink.side_effect = RuntimeError("context")
        fw.agents = Mock()
        fw.agents.close.side_effect = RuntimeError("agent")
        controller = fw.controller = _Controller()
        resource = fw.resource = Mock()
        fw._load_sink = 3
        resource.remove_sink.side_effect = RuntimeError("resource")
        with self.assertRaises(ExceptionGroup) as caught:
            fw.release()
        self.assertEqual(3, len(caught.exception.exceptions))
        tasker.remove_sink.assert_called_once_with(2)
        fw.agents.close.assert_called_once()
        resource.clear.assert_called_once()
        self.assertEqual(1, controller.inactive_calls)
        self.assertIsNone(fw._task_sinks)
        self.assertIsNone(fw.tasker)
        self.assertIsNone(fw.resource)
        self.assertIsNone(fw._load_sink)

    def test_failed_resource_clear_is_reported_and_preview_stays_connected(self):
        fw = MaaFW()
        fw.resource = Mock()
        fw.resource.clear.return_value = False
        controller = fw.controller = _Controller()
        with self.assertRaises(ExceptionGroup):
            fw.release(keep_controller=True)
        self.assertIs(controller, fw.controller)
        self.assertIsNone(fw.resource)

    def test_stop_before_post_never_submits(self):
        fw = MaaFW()
        fw.tasker = Mock()
        fw.request_stop()
        self.assertEqual("cancelled", fw.run_task("Demo"))
        fw.tasker.post_task.assert_not_called()
        fw.tasker.post_stop.assert_not_called()

    def test_resource_release_waits_for_original_job_even_if_stop_completed(self):
        from concurrent.futures import ThreadPoolExecutor

        fw = MaaFW()
        posted = threading.Event()
        allow_wait = threading.Event()
        stopped = threading.Event()
        tasker = fw.tasker = Mock(running=False)
        job = _Pending(on_wait=lambda: (posted.set(), allow_wait.wait(5)))
        job.done = False
        job.status = SimpleNamespace(cancelled=True, succeeded=False)
        tasker.post_task.return_value = job
        tasker.post_stop.return_value = _Pending(on_wait=stopped.set)
        resource = fw.resource = Mock()
        with ThreadPoolExecutor(3) as pool:
            run = pool.submit(fw.run_task, "Demo")
            self.assertTrue(posted.wait(2))
            fw.request_stop()
            fw.request_stop()
            tasker.post_stop.assert_called_once()
            first = pool.submit(fw.release)
            self.assertTrue(stopped.wait(2))
            second = pool.submit(fw.release)
            resource.clear.assert_not_called()
            self.assertFalse(first.done())
            self.assertFalse(second.done())
            allow_wait.set()
            self.assertEqual("cancelled", run.result(3))
            first.result(3)
            second.result(3)
            resource.clear.assert_called_once()

    def test_stop_waits_for_an_atomic_submission_and_does_not_release(self):
        from concurrent.futures import ThreadPoolExecutor

        fw = MaaFW()
        entering, proceed, stopped = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )
        tasker = fw.tasker = Mock(running=False)
        job = _Pending(on_wait=lambda: stopped.wait(4))
        job.status = SimpleNamespace(cancelled=True)
        job.done = False

        def submit(*args):
            entering.set()
            proceed.wait(2)
            return job

        tasker.post_task.side_effect = submit
        tasker.post_stop.side_effect = lambda: (stopped.set(), _Pending())[1]
        with ThreadPoolExecutor(2) as pool:
            run = pool.submit(fw.run_task, "Demo")
            self.assertTrue(entering.wait(2))
            stop = pool.submit(fw.request_stop)
            self.assertTrue(fw._cancel.wait(2))
            tasker.post_stop.assert_not_called()
            proceed.set()
            stop.result(3)
            self.assertEqual("cancelled", run.result(3))
            tasker.post_stop.assert_called_once()
        self.assertIs(tasker, fw.tasker)

    def test_old_callback_cannot_abort_next_task(self):
        fw = MaaFW()
        tasker = fw.tasker = Mock(running=False)
        contexts = []
        tasker.add_context_sink.side_effect = contexts.append
        job = _Pending()
        job.status = SimpleNamespace(cancelled=False, succeeded=True)
        tasker.post_task.return_value = job
        self.assertEqual("succeeded", fw.run_task("one"))
        job._on_wait = lambda: contexts[0].on_raw_notification(
            None, "Node.Recognition.Succeeded", {"Abort": True}
        )
        self.assertEqual("succeeded", fw.run_task("two"))
        self.assertFalse(fw.aborted)
        job._on_wait = lambda: contexts[-1].on_raw_notification(
            None, "Node.Recognition.Succeeded", {"Abort": True}
        )
        fw.run_task("three")
        self.assertTrue(fw.aborted)

    def test_failed_stop_wait_cannot_release_an_inflight_task(self):
        from concurrent.futures import ThreadPoolExecutor

        fw = MaaFW()
        posted, ready, wait_failed = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )
        tasker = fw.tasker = Mock(running=False)
        resource = fw.resource = Mock()
        job = _Pending(on_wait=lambda: (posted.set(), ready.wait(6)))
        job.done = False
        job.status = SimpleNamespace(cancelled=True)
        tasker.post_task.return_value = job

        def broken_wait():
            wait_failed.set()
            raise RuntimeError("stop failed")

        tasker.post_stop.return_value = _Pending(on_wait=broken_wait)
        with ThreadPoolExecutor(2) as pool:
            run = pool.submit(fw.run_task, "Demo")
            self.assertTrue(posted.wait(3))
            fw.request_stop()
            wait = pool.submit(fw.wait_stopped)
            self.assertTrue(wait_failed.wait(3))
            self.assertFalse(wait.done())
            ready.set()
            self.assertEqual("cancelled", run.result(3))
            with self.assertRaises(RuntimeError):
                wait.result(3)
        fw.release()
        resource.clear.assert_called_once()
