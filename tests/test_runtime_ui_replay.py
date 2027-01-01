import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from PySide6.QtWidgets import QApplication

from app.desktop.runtime_context import (
    RuntimeLogStore,
    RuntimeMonitorState,
)
from app.desktop.signals import ViewSignalBus
from app.presentation.monitor.controls import MonitorControls
from app.presentation.task.logs import RuntimeLogBinding
from app.presentation.task.run_controls import RunControlsViewModel
from app.view.monitor import MonitorSession
from app.view.monitor_interface.monitor_interface import MonitorInterface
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
        binding.reset.connect(
            lambda entries: rendered.__setitem__(slice(None), [e.text for e in entries])
        )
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
        assert old is not None
        old.clear()
        old.append(store_b.entries[-1])
        store_a.append("INFO", "new-a")
        self.assertEqual(["from-a", "stale-a", "new-a"], rendered)
        binding.clear()
        self.assertEqual([], rendered)
        self.assertEqual(2, len(store_b.entries))

    def test_monitor_copies_once_on_receipt_and_isolates_each_replay(self):
        state = RuntimeMonitorState()
        incoming = Mock()
        stored = incoming.copy.return_value
        stored.copy.side_effect = [object(), object()]

        state.update_frame(incoming)

        incoming.copy.assert_called_once_with()
        stored.copy.assert_not_called()
        self.assertIsNot(state.latest_frame, state.latest_frame)

    def test_monitor_binding_disconnects_old_state_and_restores_new_state(self):
        state_a = RuntimeMonitorState()
        state_b = RuntimeMonitorState()
        state_a.update_roi({"x": 1})
        state_b.update_roi({"x": 2})
        state_b.update_frame("frame-b")
        applied_rois = []
        applied_frames = []
        signals = ViewSignalBus()
        runtime = SimpleNamespace(monitor=state_a, preview=Mock())
        controls = MonitorControls(runtime, signals, MonitorSession, auto=False)
        controls.roi_changed.connect(applied_rois.append)
        controls.image_changed.connect(applied_frames.append)
        controls.bind()
        old = controls.current
        runtime.monitor = state_b
        signals.active_runtime_changed.emit("B")
        self.assertIs(state_b, controls.monitor)
        self.assertEqual([{"x": 1}, {"x": 2}], applied_rois)
        self.assertEqual(["frame-b"], applied_frames)

        state_a.update_roi({"x": 3})
        state_b.update_roi({"x": 4})
        runtime.monitor = state_a
        signals.active_runtime_changed.emit("A")
        assert old is not None
        old.roi({"x": 5})
        old.capture("stale")
        self.assertEqual([{"x": 1}, {"x": 2}, {"x": 4}, {"x": 3}], applied_rois)
        self.assertEqual(["frame-b"], applied_frames)
        self.assertIsNone(state_a.latest_frame)
        controls.shutdown()

    def test_click_mapping_uses_actual_size_and_rejects_letterbox(self):
        from PySide6.QtCore import QSize

        monitor = Mock(
            spec=MonitorInterface,
            _current_pil_image=SimpleNamespace(size=(300, 500)),
            _preview_scaled_size=QSize(150, 250),
            preview_label=SimpleNamespace(width=lambda: 250, height=lambda: 250),
        )

        def mapped(x, y):
            return MonitorInterface._map_visual_click_to_device(monitor, x, y)

        self.assertIsNone(mapped(42, 100))
        self.assertIsNone(mapped(200, 100))
        self.assertEqual((150, 250), mapped(125, 125))


class PreviewEndpoint:
    def __init__(self):
        self.requests = []
        self.releases = []
        self.frames = asyncio.Queue()
        self.entered = asyncio.Event()
        self.gate = asyncio.Event()
        self.gate.set()
        self.click = AsyncMock()

    async def subscribe(self, *, auto):
        self.requests.append(auto)
        self.entered.set()
        await self.gate.wait()
        return SimpleNamespace(next_frame=self.frames.get)

    async def unsubscribe(self, sub):
        self.releases.append(sub)
        await self.frames.put(None)


class RuntimeUiMonitorTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.a = RuntimeMonitorState()
        self.b = RuntimeMonitorState()
        self.first = PreviewEndpoint()
        self.second = PreviewEndpoint()
        self.signals = ViewSignalBus()
        self.runtime = SimpleNamespace(monitor=self.a, preview=lambda: self.first)
        self.controls = MonitorControls(
            self.runtime, self.signals, MonitorSession, auto=True
        )
        self.addAsyncCleanup(self.controls.close)
        self.controls.bind()

    async def settle(self):
        for _ in range(12):
            await asyncio.sleep(0)

    def switch(self, state, endpoint):
        self.runtime.monitor = state
        self.runtime.preview = lambda: endpoint
        self.signals.active_runtime_changed.emit("A" if state is self.a else "B")

    async def test_two_previews_share_manual_delay_until_first_frame(self):
        from PIL import Image
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        from app.desktop.coordinator import ServiceCoordinator
        from app.view.task_interface.components.monitor_widget import MonitorWidget

        page = MonitorInterface(
            Mock(spec=ServiceCoordinator, runtime=self.runtime, view_signals=self.signals)
        )
        mini = MonitorWidget(page.feed)
        page.resize(980, 680)
        page.show()
        mini.show()
        self.app.processEvents()
        try:
            self.first.gate.clear()
            page.controls.toggle()
            started = page.feed.loading_since
            assert started is not None
            overlays = [p._loading_overlay for p in (page, mini)]
            for overlay in overlays:
                self.assertEqual(overlay.loading.started, started)
                self.assertFalse(overlay.loading.showing)
                self.assertTrue(
                    overlay.testAttribute(
                        Qt.WidgetAttribute.WA_TransparentForMouseEvents
                    )
                )
                overlay.loading.clock = lambda: started + 0.151
            # Deliver the existing debounce without sleeping or changing the backend.
            page.controls._timer.stop()
            page.controls.start_manual()
            await self.first.entered.wait()
            self.assertTrue(page.controls.starting)
            self.first.gate.set()
            await self.settle()
            self.assertTrue(page.controls.running)
            self.assertFalse(page.controls.starting)
            self.assertTrue(page.monitor_control_button.isEnabled())
            self.assertEqual(page.feed.loading_since, started)
            for overlay in overlays:
                overlay.loading.refresh()
                self.assertTrue(overlay.loading.showing)
                self.assertFalse(overlay.grab().isNull())
            mini.hide()
            self.assertFalse(overlays[1].loading.showing)
            mini.show()
            self.assertTrue(overlays[1].loading.showing)
            visits = []
            page.feed.open_requested.connect(lambda: visits.append(1))
            QTest.mouseClick(mini.preview_label, Qt.MouseButton.LeftButton)
            self.assertEqual(visits, [1])
            page._on_preview_clicked(10, 10)
            self.first.click.assert_not_called()
            delivered = []
            page.feed.loading_changed.connect(delivered.append)
            frame = None
            for _ in range(2):
                frame = SimpleNamespace(
                    connection_id="A", size=(160, 90), image=Image.new("RGB", (160, 90))
                )
                await self.first.frames.put(frame)
                await self.settle()
                self.assertIs(page.frame, frame)
                self.assertIsNotNone(mini._preview_pixmap)
                self.assertFalse(page.feed.loading)
            self.assertEqual(delivered, [False])
            self.assertTrue(
                all(o.isHidden() and not o.loading.showing for o in overlays)
            )
            old = page.controls.current
            self.switch(self.b, self.second)
            assert old is not None
            assert frame is not None
            old.capture(frame.image)
            await self.settle()
            self.assertIsNone(page._display_frame)
            self.assertIsNone(mini._preview_pixmap)
        finally:
            self.first.gate.set()
            await page.release_preview()
            mini.close()
            page.close()
            mini.deleteLater()
            page.deleteLater()

    async def test_preview_wait_clears_on_failure_switch_and_stop_without_frame(self):
        controls = self.controls
        self.first.subscribe = AsyncMock(side_effect=RuntimeError("offline"))
        controls.start_manual()
        self.assertTrue(controls.waiting_for_frame)
        await self.settle()
        self.assertFalse(controls.waiting_for_frame)
        controls.toggle()
        self.assertTrue(controls.waiting_for_frame)
        self.switch(self.b, self.second)
        self.assertFalse(controls.waiting_for_frame)
        controls.start_manual()
        await self.settle()
        self.assertTrue(controls.waiting_for_frame)
        self.assertFalse(controls.busy)
        controls.toggle()
        self.assertFalse(controls.waiting_for_frame)
        await self.settle()
        self.assertFalse(controls.running)
        self.assertEqual(len(self.second.releases), 1)

    async def test_manual_preview_survives_end_of_run(self):
        self.controls.start_manual()
        await self.settle()
        self.a.set_ready(True)
        self.a.set_ready(False)
        self.controls.set_auto(False)
        await self.settle()
        self.assertTrue(self.controls.running)
        self.assertEqual([False], self.first.requests)
        self.assertEqual([], self.first.releases)
        self.switch(self.b, self.second)
        await self.settle()
        self.assertEqual(1, len(self.first.releases))

    async def test_switch_closes_old_subscription_without_touching_task(self):
        self.a.set_ready(True)
        await self.settle()
        self.assertTrue(self.controls.running)
        self.b.set_ready(True)
        self.switch(self.b, self.second)
        self.signals.active_runtime_changed.emit("B")
        await self.settle()
        self.assertEqual(1, len(self.first.releases))
        self.assertEqual([True], self.second.requests)
        self.assertTrue(self.controls.running)
        self.b.set_ready(False)
        await self.settle()
        self.assertFalse(self.controls.running)
        self.assertEqual(1, len(self.second.releases))
        self.assertTrue(self.a.ready)

    async def test_pending_start_on_aba_switch_and_exit_waits_for_exactly_one_release(
        self,
    ):
        self.first.gate.clear()
        self.a.set_ready(True)
        await self.first.entered.wait()
        old = self.controls.current
        self.switch(self.b, self.second)
        self.a.set_ready(False)
        self.switch(self.a, self.first)
        await self.settle()
        assert old is not None
        old.capture("stale")
        self.assertIsNone(self.a.latest_frame)
        closing = asyncio.create_task(self.controls.close())
        await self.settle()
        self.assertFalse(closing.done())
        self.first.gate.set()
        await asyncio.wait_for(closing, timeout=1)
        self.assertEqual(1, len(self.first.releases))
        self.assertFalse(self.controls.running)
        self.assertFalse(self.controls.starting)
        self.assertEqual([], self.second.requests)

    async def test_click_and_manual_debounce_do_not_cross_switch(self):
        self.controls.toggle()
        self.switch(self.b, self.second)
        self.assertFalse(self.controls.busy)
        self.controls.start_manual()
        frame = SimpleNamespace(connection_id="B", size=(5, 10), image="frame-b")
        await self.second.frames.put(frame)
        await self.settle()
        self.assertIs(frame, self.controls.frame)
        self.controls.click(frame, 1, 2)
        self.switch(self.a, self.first)
        await self.settle()
        self.first.click.assert_not_called()
        self.second.click.assert_not_called()
        self.assertEqual([], self.first.requests)
        self.assertEqual("frame-b", self.b.latest_frame)

    async def test_start_finishes_after_page_switch_releases_without_rendering(self):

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
        from app.core.model import CoreError

        endpoint = SimpleNamespace(click=AsyncMock())
        session = MonitorSession(endpoint, on_frame=Mock(), on_ended=Mock())
        session.frame = SimpleNamespace(connection_id="B", size=(5, 10))
        with self.assertRaisesRegex(CoreError, "STALE_FRAME"):
            await session.click(SimpleNamespace(connection_id="A", size=(5, 10)), 0, 0)
        with self.assertRaisesRegex(CoreError, "STALE_FRAME"):
            await session.click(SimpleNamespace(connection_id="B", size=(10, 5)), 0, 0)
        endpoint.click.assert_not_called()
        await session.click(session.frame, 4, 9)
        endpoint.click.assert_awaited_once_with("B", 4, 9)


def test_debug_and_task_logs_follow_the_same_bounded_history(editor, monkeypatch):
    from app.common.config import cfg
    from app.view.test_interface.test_interface import TestInterface

    coordinator, _, _ = editor
    saved = cfg.get
    monkeypatch.setattr(
        cfg, "get", lambda key: 2 if key is cfg.log_max_images else saved(key)
    )
    logs = coordinator.runtime.logs
    logs.append("INFO", "old")
    logs.append("INFO", "middle")
    logs.append("INFO", "**new**")
    task = LogoutputWidget(coordinator)
    controls = RunControlsViewModel(coordinator.runtime, coordinator.view_signals)
    controls.bind()
    debug = TestInterface(coordinator, controls=controls, replay=Mock())
    try:
        assert len(task._log_items) == 2
        assert task._log_items[-1]._data.has_rich_content
        assert debug.log_view.blockCount() == 3
        kept = task._log_items[-1]
        logs.append("INFO", "live")
        assert task._log_items[0] is kept
        assert coordinator.select_config("B")
        assert not task._log_items
        assert not debug.log_view.toPlainText()
        logs.append("INFO", "background")
        assert not task._log_items
        assert coordinator.select_config("A")
        assert len(task._log_items) == 2
        assert debug.log_view.toPlainText().count("background") == 1
        task.clear_log()
        assert not logs.entries
        assert not task._log_items
        assert not debug.log_view.toPlainText()
    finally:
        task.deleteLater()
        debug.deleteLater()
        controls.unbind()
