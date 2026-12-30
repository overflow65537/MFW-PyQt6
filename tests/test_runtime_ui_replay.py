import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from PySide6.QtWidgets import QApplication

from app.desktop.runtime_context import (
    RuntimeLogStore,
    RuntimeMonitorState,
)
from app.view.monitor_interface.monitor_interface import MonitorInterface
from app.presentation.task.logs import RuntimeLogBinding
from app.desktop.signals import ViewSignalBus
from app.view.task_interface.components.logoutput_widget import LogoutputWidget


class RuntimeUiReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_log_binding_disconnects_old_store_and_replays_new_history(self):
        store_a = RuntimeLogStore()
        store_b = RuntimeLogStore()
        store_a.append("INFO", "from-a")
        store_b.append("WARNING", "from-b")
        rendered = []
        signals = ViewSignalBus()
        runtime = SimpleNamespace(logs=store_a)
        binding = RuntimeLogBinding(runtime, signals)
        binding.reset.connect(lambda entries: rendered.__setitem__(slice(None), [e.text for e in entries]))
        binding.added.connect(lambda e: rendered.append(e.text))
        binding.bind()
        old = binding.current
        self.assertEqual(["from-a"], rendered)
        runtime.logs = store_b
        signals.active_runtime_changed.emit("B")
        self.assertEqual(["from-b"], rendered)
        store_a.append("INFO", "stale-a")
        store_b.append("INFO", "live-b")
        self.assertEqual(["from-b", "live-b"], rendered)
        runtime.logs = store_a
        signals.active_runtime_changed.emit("A")
        signals.active_runtime_changed.emit("A")
        # Simulate deliveries queued before disconnection.
        old.clear()
        old.append(store_b.entries[-1])
        store_a.append("INFO", "new-a")
        self.assertEqual(["from-a", "stale-a", "new-a"], rendered)
        binding.clear()
        self.assertEqual([], rendered)
        self.assertEqual(2, len(store_b.entries))

    def test_monitor_binding_disconnects_old_state_and_restores_new_state(self):
        state_a = RuntimeMonitorState()
        state_b = RuntimeMonitorState()
        state_a.update_roi({"x": 1})
        state_b.update_roi({"x": 2})
        state_b.update_frame("frame-b")
        applied_rois = []
        applied_frames = []
        monitor = SimpleNamespace(
            service_coordinator=SimpleNamespace(
                runtime=SimpleNamespace(monitor=state_b),
            ),
            _runtime_monitor_state=state_a,
            _on_preview_ready=Mock(),
            _on_recognition_roi=Mock(side_effect=lambda roi: applied_rois.append(roi)),
            _create_monitor_session=Mock(),
            _clear_preview_widgets=Mock(),
            _roi_store=SimpleNamespace(
                update=Mock(side_effect=lambda roi: applied_rois.append(roi))
            ),
            _apply_preview_from_pil=Mock(
                side_effect=lambda frame, persist=False: applied_frames.append(frame)
            ),
        )
        monitor._restore_runtime_monitor_state = lambda: (
            MonitorInterface._restore_runtime_monitor_state(monitor)
        )
        state_a.roi_changed.connect(monitor._on_recognition_roi)
        state_a.ready_changed.connect(monitor._on_preview_ready)

        MonitorInterface._bind_runtime_context(monitor)

        self.assertIs(state_b, monitor._runtime_monitor_state)
        self.assertEqual([{"x": 2}], applied_rois)
        self.assertEqual(["frame-b"], applied_frames)

        state_a.update_roi({"x": 3})
        monitor._on_recognition_roi.assert_not_called()
        state_b.update_roi({"x": 4})
        monitor._on_recognition_roi.assert_called_once_with({"x": 4})

        state_a.set_ready(True)
        monitor._on_preview_ready.assert_not_called()
        state_b.set_ready(True)
        monitor._on_preview_ready.assert_called_once_with(True)

    def test_click_mapping_uses_actual_size_and_rejects_letterbox(self):
        from PySide6.QtCore import QSize

        monitor = SimpleNamespace(
            _current_pil_image=SimpleNamespace(size=(300, 500)),
            _preview_scaled_size=QSize(150, 250),
            preview_label=SimpleNamespace(width=lambda: 250, height=lambda: 250),
        )
        mapped = lambda x, y: MonitorInterface._map_visual_click_to_device(
            monitor, x, y
        )
        self.assertIsNone(mapped(42, 100))
        self.assertIsNone(mapped(200, 100))
        self.assertEqual((150, 250), mapped(125, 125))

    def test_manual_preview_survives_end_of_run(self):
        monitor = SimpleNamespace(
            _session=SimpleNamespace(auto=False, monitoring_active=True),
            _request_stop_monitoring=Mock(),
        )
        MonitorInterface._on_preview_ready(monitor, False)
        monitor._request_stop_monitoring.assert_not_called()
        monitor._session.auto = True
        MonitorInterface._on_preview_ready(monitor, False)
        monitor._request_stop_monitoring.assert_called_once()


class RuntimeUiMonitorTests(unittest.IsolatedAsyncioTestCase):
    async def test_switch_closes_old_subscription_without_touching_task(self):
        old = SimpleNamespace(monitoring_active=True, stop=AsyncMock())
        state = RuntimeMonitorState()
        state.set_ready(True)
        runtime = SimpleNamespace(monitor=state, config_id="B")
        monitor = SimpleNamespace(
            _session=old,
            _start_debounce_timer=Mock(),
            _set_loading=Mock(),
            _set_monitor_control_running=Mock(),
            _set_control_button_enabled=Mock(),
            _runtime_monitor_state=RuntimeMonitorState(),
            _bind_runtime_context=lambda: setattr(
                monitor, "_runtime_monitor_state", state
            ),
            _on_preview_ready=Mock(),
            service_coordinator=SimpleNamespace(runtime=runtime),
        )
        MonitorInterface._on_runtime_config_changed(monitor, "A")
        old.stop.assert_not_called()
        MonitorInterface._on_runtime_config_changed(monitor, "B")
        await asyncio.sleep(0)
        old.stop.assert_awaited_once()
        monitor._on_preview_ready.assert_called_once_with(True)

    async def test_start_finishes_after_page_switch_releases_without_rendering(self):
        from app.view.monitor import MonitorSession

        gate = asyncio.Event()
        entered = asyncio.Event()
        sub = Mock()

        async def subscribe(**kwargs):
            entered.set()
            await gate.wait()
            return sub

        endpoint = SimpleNamespace(subscribe=subscribe, unsubscribe=AsyncMock())
        frame = Mock()
        session = MonitorSession(endpoint, on_frame=frame, on_ended=Mock())
        task = asyncio.create_task(session.start(auto=True))
        await entered.wait()
        await session.stop()
        gate.set()
        self.assertFalse(await task)
        endpoint.unsubscribe.assert_awaited_once_with(sub)
        self.assertFalse(session.monitoring_active)
        frame.assert_not_called()

    async def test_click_never_uses_a_new_connection_for_the_previous_frame(self):
        from app.view.monitor import MonitorSession
        from app.core.model import CoreError

        endpoint = SimpleNamespace(click=AsyncMock())
        session = MonitorSession(endpoint, on_frame=Mock(), on_ended=Mock())
        session.frame = SimpleNamespace(connection_id="B", size=(5, 10))
        with self.assertRaisesRegex(CoreError, "STALE_FRAME"):
            await session.click(SimpleNamespace(connection_id="A", size=(5, 10)), 0, 0)
        endpoint.click.assert_not_called()
        await session.click(session.frame, 4, 9)
        endpoint.click.assert_awaited_once_with("B", 4, 9)


def test_debug_and_task_logs_follow_the_same_bounded_history(editor, monkeypatch):
    from app.view.test_interface.test_interface import TestInterface
    from app.common.config import cfg

    coordinator, _, _ = editor
    saved = cfg.get
    monkeypatch.setattr(cfg, "get", lambda key: 2 if key is cfg.log_max_images else saved(key))
    logs = coordinator.runtime.logs
    logs.append("INFO", "old")
    logs.append("INFO", "middle")
    logs.append("INFO", "**new**")
    task = LogoutputWidget(coordinator)
    debug = TestInterface(coordinator)
    try:
        assert len(task._log_items) == 2
        assert task._log_items[-1]._data.has_rich_content
        assert debug._log_view.blockCount() == 3
        kept = task._log_items[-1]
        logs.append("INFO", "live")
        assert task._log_items[0] is kept
        assert coordinator.select_config("B")
        assert not task._log_items
        assert not debug._log_view.toPlainText()
        logs.append("INFO", "background")
        assert not task._log_items
        assert coordinator.select_config("A")
        assert len(task._log_items) == 2
        assert debug._log_view.toPlainText().count("background") == 1
        task.clear_log()
        assert not logs.entries
        assert not task._log_items
        assert not debug._log_view.toPlainText()
    finally:
        task.deleteLater()
        debug.deleteLater()
