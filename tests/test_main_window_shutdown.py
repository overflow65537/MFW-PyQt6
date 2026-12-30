import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from app.view.main_window.main_window import MainWindow


class MainWindowShutdownFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_graceful_stop_starts_sync_cleanup_after_runtime_tasks_finish(self):
        coordinator = SimpleNamespace(
            close=AsyncMock(return_value=[]),
        )
        harness = SimpleNamespace(
            service_coordinator=coordinator,
            archives=SimpleNamespace(close=AsyncMock()),
            _shutdown_stop_task=object(),
            _start_shutdown_cleanup_thread=Mock(),
        )

        await MainWindow._stop_all_runtimes_before_cleanup(harness)

        harness.archives.close.assert_awaited_once()
        self.assertEqual(coordinator.close.await_count, 2)
        self.assertEqual(coordinator.close.await_args_list[0].kwargs, {"timeout": 5.0})
        self.assertIsNone(harness._shutdown_stop_task)
        harness._start_shutdown_cleanup_thread.assert_called_once_with()

    async def test_cancelled_graceful_stop_does_not_destroy_live_objects(self):
        coordinator = SimpleNamespace(
            close=AsyncMock(side_effect=asyncio.CancelledError),
        )
        harness = SimpleNamespace(
            service_coordinator=coordinator,
            archives=SimpleNamespace(close=AsyncMock()),
            _shutdown_stop_task=object(),
            _start_shutdown_cleanup_thread=Mock(),
        )

        with self.assertRaises(asyncio.CancelledError):
            await MainWindow._stop_all_runtimes_before_cleanup(harness)

        self.assertIsNone(harness._shutdown_stop_task)
        harness._start_shutdown_cleanup_thread.assert_not_called()

    async def test_slow_native_wait_keeps_window_alive(self):
        started = asyncio.Event()
        finished = asyncio.Event()
        async def close(timeout=None):
            if timeout is not None:
                return ["A"]
            started.set()
            await finished.wait()
        harness = SimpleNamespace(service_coordinator=SimpleNamespace(close=close),
                                  archives=SimpleNamespace(close=AsyncMock()),
                                  _start_shutdown_cleanup_thread=Mock())
        waiting = asyncio.create_task(MainWindow._stop_all_runtimes_before_cleanup(harness))
        await asyncio.wait_for(started.wait(), 1)
        harness._start_shutdown_cleanup_thread.assert_not_called()
        finished.set()
        await waiting
        harness._start_shutdown_cleanup_thread.assert_called_once_with()


class MainWindowShutdownSchedulingTests(unittest.TestCase):
    def test_missing_running_loop_falls_back_without_creating_coroutine(self):
        harness = SimpleNamespace(
            _shutdown_cleanup_completed=False,
            _shutdown_cleanup_started=False,
            _allow_window_close=False,
            _start_shutdown_cleanup_thread=Mock(),
        )

        with patch("app.view.main_window.main_window.logger"):
            MainWindow.clear_thread_async(harness)

        self.assertTrue(harness._shutdown_cleanup_started)
        harness._start_shutdown_cleanup_thread.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()