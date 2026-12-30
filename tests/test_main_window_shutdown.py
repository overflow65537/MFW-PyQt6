"""Exercise public exit paths, including a worker still running after cancellation."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from app.desktop.lifetime import DesktopShutdown
from app.view.main_window.exit_flow import WindowExit
from app.view.main_window.update_drain import UpdateDrain


def services():
    return SimpleNamespace(
        coordinator=SimpleNamespace(
            begin_shutdown=Mock(),
            close=AsyncMock(return_value=[]),
            options=SimpleNamespace(has_drafts=False),
            runtime=SimpleNamespace(stop_notification_thread=Mock()),
        ),
        preview=SimpleNamespace(close=AsyncMock()),
        archives=SimpleNamespace(close=AsyncMock(), cancel=Mock()),
        updates=SimpleNamespace(close=AsyncMock(), begin_shutdown=Mock()),
    )


class DesktopShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def test_duplicate_close_and_slow_cleanup_are_shielded(self):
        deps = services()
        entered, release = asyncio.Event(), asyncio.Event()

        async def close(timeout=None):
            if timeout:
                return ["A"]
            entered.set()
            await release.wait()

        deps.coordinator.close.side_effect = close
        owner = DesktopShutdown(**vars(deps), waiting=Mock())
        first = asyncio.create_task(owner.wait())
        second = asyncio.create_task(owner.wait())
        await asyncio.wait_for(entered.wait(), 2)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        self.assertFalse(second.done())
        self.assertFalse(owner.completed)
        deps.coordinator.runtime.stop_notification_thread.assert_not_called()
        deps.updates.close.assert_not_called()
        release.set()
        await second
        await owner.wait()
        self.assertTrue(owner.completed)
        deps.coordinator.begin_shutdown.assert_called_once()
        self.assertEqual(
            deps.coordinator.close.await_args_list, [call(timeout=5.0), call()]
        )
        deps.coordinator.runtime.stop_notification_thread.assert_called_once()
        deps.preview.close.assert_awaited_once()
        deps.archives.close.assert_awaited_once()
        deps.updates.close.assert_awaited_once()

    async def test_synchronous_notification_cleanup_does_not_block_event_loop(self):
        deps = services()
        loop = asyncio.get_running_loop()
        entered = asyncio.Event()
        import threading

        release = threading.Event()

        def notify():
            loop.call_soon_threadsafe(entered.set)
            release.wait(3)

        deps.coordinator.runtime.stop_notification_thread.side_effect = notify
        owner = DesktopShutdown(**vars(deps), waiting=Mock())
        shutdown = asyncio.create_task(owner.wait())
        await asyncio.wait_for(entered.wait(), 1)
        self.assertFalse(owner.completed)
        release.set()
        await asyncio.wait_for(shutdown, 1)

    async def test_failure_does_not_destroy_window_or_skip_live_sibling(self):
        deps = services()
        owner = DesktopShutdown(**vars(deps), waiting=Mock())
        deps.coordinator.close.side_effect = [RuntimeError("failed"), [], []]
        with self.assertRaisesRegex(RuntimeError, "failed"):
            await owner.wait()
        self.assertFalse(owner.completed)
        deps.preview.close.assert_awaited_once()
        deps.archives.close.assert_awaited_once()
        deps.coordinator.runtime.stop_notification_thread.assert_not_called()
        await owner.wait()
        self.assertTrue(owner.completed)
        deps.coordinator.begin_shutdown.assert_called_once()

    async def test_worker_stays_owned_until_wait_confirms_termination(self):
        worker = Mock()
        worker.isRunning.return_value = True
        worker.wait.return_value = False
        first = Mock()
        first.suspend_updates.return_value = [worker, None]
        second = Mock()
        second.suspend_updates.return_value = [worker]
        workers = UpdateDrain(first, second)
        worker.stop.side_effect = lambda: second.suspend_updates.assert_called_once()
        workers.begin_shutdown()
        waiting = asyncio.create_task(workers.close())
        await asyncio.sleep(0.04)
        worker.stop.assert_called_once()
        worker.terminate.assert_not_called()
        self.assertFalse(waiting.done())
        self.assertEqual(workers.workers, (worker,))
        worker.wait.return_value = True
        await asyncio.wait_for(waiting, 1)
        self.assertEqual(workers.workers, ())


class WindowExitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        self.window.stackedWidget = QWidget(self.window)
        self.cleanup = Mock()
        deps = self.deps = services()
        self.flow = WindowExit(self.window, **vars(deps), cleanup=[self.cleanup])
        self.window.show()

    def tearDown(self):
        self.flow.overlay.end()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(self.window, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_cancel_then_accept_drafts_before_shutdown(self):
        self.deps.coordinator.options.has_drafts = True
        self.flow.user_close()
        prompt = self.flow._prompt
        self.flow.user_close()
        self.assertIs(prompt, self.flow._prompt)
        prompt.finished.emit(QDialog.DialogCode.Rejected)
        self.assertFalse(self.flow.started)
        self.assertTrue(self.window.stackedWidget.isEnabled())
        self.cleanup.assert_not_called()
        self.deps.coordinator.begin_shutdown.assert_not_called()
        self.flow.user_close()
        self.flow._prompt.finished.emit(QDialog.DialogCode.Accepted)
        self.assertTrue(self.flow.started)
        self.flow.user_close()
        self.cleanup.assert_called_once()
        self.assertFalse(self.window.stackedWidget.isEnabled())
        asyncio.run(self.flow.finish())
        self.assertTrue(self.flow.completed)

    def test_ipc_without_an_active_loop_is_drained_by_entry_point(self):
        self.deps.coordinator.options.has_drafts = True
        self.flow.prepare()
        self.flow.request()
        self.assertIsNone(self.flow._prompt)
        self.assertFalse(self.flow.completed)
        self.deps.preview.close.assert_not_called()
        asyncio.run(self.flow.finish())
        self.assertTrue(self.flow.completed)

    def test_direct_qt_exit_also_shuts_down_the_services(self):
        asyncio.run(self.flow.finish())
        self.deps.updates.close.assert_awaited_once()
        self.deps.preview.close.assert_awaited_once()
        self.cleanup.assert_called_once()
        self.assertTrue(self.flow.completed)
