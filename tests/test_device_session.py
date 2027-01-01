"""Exercise the same connection and control paths used by headless runs and previews."""

import asyncio
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from app.core.device.connection import Connector
from app.core.device.session import DeviceSession
from app.core.model import CoreError
from app.core.plan import DeviceSpec


def spec(kind="Custom", **options):
    values = {"trust_custom_controller": True, **options}
    return DeviceSpec(
        Path.cwd(),
        {"name": "A", "type": kind, "custom": {"library": "mock.dll"}},
        {"controller_type": "A", "A": values},
        {"name": "R"},
    )


class AdbDetectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.native = Mock()
        self.stop = asyncio.Event()
        self.device = SimpleNamespace(
            config={},
            name="Android",
            address="localhost:50001",
            adb_path="adb",
            screencap_methods=7,
            input_methods=1,
        )
        self.connector = Connector(
            spec("Adb", input_methods=2, emulator_path="emulator.exe"),
            self.native,
            Mock(),
        )
        self.addCleanup(self.connector.close)

    async def test_adb_detection_runs_outside_event_loop_and_preserves_inputs(self):
        host = threading.get_ident()
        ids = []

        def detect():
            ids.append(threading.get_ident())
            return [self.device]

        self.native.detect_adb.side_effect = detect
        with patch.object(self.connector, "_pause") as wait:
            await self.connector.connect(self.stop)
        self.assertNotEqual(host, ids[0])
        self.native.connect_adb.assert_called_once_with(
            "adb", "localhost:50001", 7, 2, {}
        )
        self.assertNotIn("input_methods", self.connector.detected)
        wait.assert_awaited_once_with(5)

    async def test_explicit_adb_target_does_not_run_unrelated_emulator_managers(self):
        fixed = Connector(
            spec(
                "Adb",
                adb_path="adb",
                address="localhost:5555",
                screencap_methods=2,
                input_methods=1,
            ),
            self.native,
            Mock(),
        )
        self.addCleanup(fixed.close)
        with patch.object(fixed, "_pause"):
            await fixed.connect(self.stop)
        self.native.detect_adb.assert_not_called()
        self.native.connect_adb.assert_called_once_with(
            "adb", "localhost:5555", 2, 1, {}
        )
        self.assertEqual(fixed.target, "adb:127.0.0.1:5555")

    async def test_stop_during_detection_discards_result_and_prevents_launch(self):
        loop = asyncio.get_running_loop()

        def detect():
            loop.call_soon_threadsafe(self.stop.set)
            return [self.device]

        self.native.detect_adb.side_effect = detect
        with (
            patch("app.core.device.connection._launch") as launch,
            self.assertRaisesRegex(CoreError, "CANCELLED"),
        ):
            await self.connector.connect(self.stop)
        self.native.connect_adb.assert_not_called()
        self.assertEqual(self.connector.detected, {})
        launch.assert_not_called()

    async def test_stop_during_connection_defers_cleanup_without_capture(self):
        session = DeviceSession(self.native, Mock())
        entered = threading.Event()
        release = threading.Event()

        def connect(*args):
            entered.set()
            release.wait(3)
            return True

        self.native.detect_adb.return_value = [self.device]
        self.native.connect_adb.side_effect = connect
        task = asyncio.create_task(session.acquire_run(self.connector.spec, self.stop))
        self.assertTrue(await asyncio.to_thread(entered.wait, 2))
        self.stop.set()
        self.native.deactivate_controller.assert_not_called()
        release.set()
        with self.assertRaisesRegex(CoreError, "CANCELLED"):
            await task
        self.native.deactivate_controller.assert_called_once()
        self.native.screencap_test.assert_not_called()

    async def test_same_physical_device_is_not_controlled_by_two_instances(self):
        self.native.detect_adb.return_value = [self.device]
        with patch.object(self.connector, "_pause"):
            await self.connector.connect(self.stop)
        other = Connector(spec("Adb"), self.native, Mock())
        self.addCleanup(other.close)
        with self.assertRaisesRegex(CoreError, "DEVICE_BUSY"):
            await other.connect(self.stop)
        self.native.connect_adb.assert_called_once()


class DeviceSessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.native = Mock()
        self.native.screencap_test.side_effect = lambda: np.zeros((10, 15, 3), np.uint8)
        self.events = []
        self.device = DeviceSession(
            self.native, lambda name, **data: self.events.append((name, data)), fps=60
        )
        self.addAsyncCleanup(self.device.close)

    async def test_run_and_previews_share_one_connection_click_validates_origin(self):
        a, b = await asyncio.gather(
            self.device.subscribe(spec()), self.device.subscribe(spec())
        )
        first = await asyncio.wait_for(a.next_frame(), 2)
        self.assertEqual(first.size, (15, 10))
        first.image.putpixel((1, 1), (255, 0, 0))
        self.assertEqual((await b.next_frame()).image.getpixel((1, 1)), (0, 0, 0))
        await self.device.acquire_run(spec(), asyncio.Event())
        with self.assertRaisesRegex(CoreError, "DEVICE_BUSY"):
            await self.device.click(first.connection_id, 2, 1)
        await a.close()
        await self.device.release_run()
        self.native.deactivate_controller.assert_not_called()
        self.native.connect_custom_controller.assert_called_once()
        await self.device.click(first.connection_id, 14, 9)
        self.native.click.assert_called_once_with(14, 9)
        with self.assertRaisesRegex(CoreError, "INVALID_COORDINATES"):
            await self.device.click(first.connection_id, 15, 5)
        await b.close()
        await b.close()
        self.native.deactivate_controller.assert_called_once()
        c = await self.device.subscribe(spec())
        self.assertNotEqual(first.connection_id, (await c.next_frame()).connection_id)
        with self.assertRaisesRegex(CoreError, "STALE_FRAME"):
            await self.device.click(first.connection_id, 1, 1)

    async def test_no_subscriber_means_no_preview_and_incompatible_target_is_rejected(
        self,
    ):
        await self.device.acquire_run(spec(), asyncio.Event())
        self.assertIsNone(self.device._loop)
        self.native.screencap_test.assert_not_called()
        with self.assertRaisesRegex(CoreError, "INCOMPATIBLE_DEVICE"):
            await self.device.subscribe(spec(display_short_side=32))
        snapshot = await self.device.snapshot()
        assert snapshot is not None
        self.assertTrue(snapshot.startswith(bytes([137, 80, 78, 71])))
        await self.device.release_run()
        self.assertIsNone(await self.device.snapshot())
        self.native.screencap_test.assert_called_once()

    async def test_one_capture_in_flight_and_close_waits_for_native_return(self):
        entered = threading.Event()
        release = threading.Event()

        def capture():
            entered.set()
            release.wait(3)
            return np.zeros((10, 15, 3), np.uint8)

        self.native.screencap_test.side_effect = capture
        subscription = await self.device.subscribe(spec())
        self.assertTrue(await asyncio.to_thread(entered.wait, 2))
        closing = asyncio.create_task(subscription.close())
        await asyncio.sleep(0.05)
        self.assertFalse(closing.done())
        self.native.screencap_test.assert_called_once()
        self.native.deactivate_controller.assert_not_called()
        release.set()
        await closing
        self.native.deactivate_controller.assert_called_once()

    async def test_repeated_cancellation_waits_for_capture_before_disconnect(self):
        entered, release = threading.Event(), threading.Event()

        def capture():
            entered.set()
            release.wait(4)
            return np.zeros((10, 15, 3), np.uint8)

        self.native.screencap_test.side_effect = capture
        task = asyncio.create_task(self.device.capture(spec()))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            for _ in range(3):
                task.cancel()
                await asyncio.sleep(0)
            self.assertIsNotNone(self.device.connection_id)
            self.native.deactivate_controller.assert_not_called()
        finally:
            release.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.native.deactivate_controller.assert_called_once()

    async def test_cancel_during_unsubscribe_cannot_leave_an_unowned_preview(self):
        entered, release = threading.Event(), threading.Event()

        def capture():
            entered.set()
            release.wait(4)
            return np.zeros((10, 15, 3), np.uint8)

        self.native.screencap_test.side_effect = capture
        sub = await self.device.subscribe(spec())
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            closing = asyncio.create_task(sub.close())
            await asyncio.sleep(0)
            closing.cancel()
            await asyncio.sleep(0)
            closing.cancel()
        finally:
            release.set()
        with self.assertRaises(asyncio.CancelledError):
            await closing
        self.assertTrue(sub.closed)
        self.assertIsNone(self.device.connection_id)
        self.native.deactivate_controller.assert_called_once()

    async def test_late_capture_failure_keeps_the_callers_cancellation(self):
        entered, release = threading.Event(), threading.Event()

        def capture():
            entered.set()
            release.wait(4)
            return None

        self.native.screencap_test.side_effect = capture
        task = asyncio.create_task(self.device.capture(spec()))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            task.cancel()
            await asyncio.sleep(0)
        finally:
            release.set()
        with self.assertRaises(asyncio.CancelledError) as raised:
            await task
        cause = raised.exception.__cause__
        assert isinstance(cause, CoreError)
        self.assertEqual(cause.code, "EMPTY_FRAME")
        self.native.deactivate_controller.assert_called_once()

    async def test_disconnect_ends_subscriptions_without_stopping_a_run(self):
        self.native.screencap_test.side_effect = RuntimeError("lost")
        await self.device.acquire_run(spec(), asyncio.Event())
        sub = await self.device.subscribe(spec())
        with self.assertRaisesRegex(CoreError, "PREVIEW_CLOSED"):
            await asyncio.wait_for(sub.next_frame(), 1)
        self.native.deactivate_controller.assert_not_called()
        self.native.request_stop.assert_not_called()
        await self.device.release_run()
        self.native.deactivate_controller.assert_called_once()
