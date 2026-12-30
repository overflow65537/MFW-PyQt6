"""Single-owner device connection. Runs and previews acquire separate uses."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from io import BytesIO
import time
from uuid import uuid4

from PIL import Image

from app.core.device.connection import Connector
from app.core.model import CoreError
from app.core.plan import DeviceSpec
from app.core.runner.executors import finish_before_cancel
from app.core.runner.maafw import MaaFW


@dataclass(frozen=True, slots=True)
class Frame:
    connection_id: str
    number: int
    timestamp: float
    image: Image.Image = field(repr=False)

    @property
    def size(self) -> tuple[int, int]:
        return self.image.size


class Subscription:
    """Pull the latest frame. A slow client never blocks capture or queues frames."""

    def __init__(self, session: DeviceSession):
        self._session = session
        self._changed = asyncio.Event()
        self._last: tuple[str, int] | None = None
        self.closed = False

    async def next_frame(self) -> Frame:
        while not self.closed:
            self._changed.clear()
            frame = self._session.latest
            if frame and self._last != (frame.connection_id, frame.number):
                self._last = (frame.connection_id, frame.number)
                return replace(frame, image=frame.image.copy())
            await self._changed.wait()
        raise CoreError("PREVIEW_CLOSED")

    def _end(self):
        self.closed = True
        self._changed.set()

    async def close(self) -> None:
        # A capture may still own the device lock when the view goes away.
        await finish_before_cancel(self._session.unsubscribe(self))


def _capture(native: MaaFW) -> Image.Image:
    pixels = native.screencap_test()
    if pixels is None or not pixels.size:
        raise CoreError("EMPTY_FRAME")
    return Image.fromarray(pixels[..., ::-1])


def _encode(image: Image.Image) -> bytes:
    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


class DeviceSession:
    def __init__(self, native: MaaFW, emit, *, fps: int = 10):
        self.native = native
        self.emit = emit
        self.fps = fps
        self.connection_id: str | None = None
        self.connector: Connector | None = None
        self.latest: Frame | None = None
        self._number = 0
        self._operation = asyncio.Lock()
        self._subscribers: set[Subscription] = set()
        self._loop: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._running = False
        self._closed = False
        self._close_requested = asyncio.Event()

    def validate(self, spec: DeviceSpec) -> None:
        if self._closed:
            raise CoreError("CLOSED")
        if self.connector and not self.connector.compatible(spec):
            raise CoreError("INCOMPATIBLE_DEVICE")

    async def _connect(self, spec: DeviceSpec, stop: asyncio.Event) -> Connector:
        self.validate(spec)
        if stop.is_set():
            raise CoreError("CANCELLED")
        if self.connector:
            return self.connector
        connector = Connector(spec, self.native, self.emit)
        try:
            await connector.connect(stop)
        except BaseException:
            try:
                await asyncio.to_thread(self.native.deactivate_controller)
            finally:
                connector.close()
            raise
        self.connector = connector
        self.connection_id = uuid4().hex
        self.emit(
            "device_connected",
            connection_id=self.connection_id,
            controller=connector.name,
            platform=connector.kind,
        )
        return connector

    async def acquire_run(self, spec: DeviceSpec, stop: asyncio.Event) -> Connector:
        async with self._operation:
            connector = await self._connect(spec, stop)
            self._running = True
            return connector

    async def _disconnect(self) -> None:
        connector, self.connector = self.connector, None
        previous, self.connection_id = self.connection_id, None
        self.latest = None
        if connector:
            try:
                await asyncio.to_thread(self.native.deactivate_controller)
            finally:
                connector.close()
                self.emit("device_disconnected", connection_id=previous)

    async def reconnect(self, spec: DeviceSpec, stop: asyncio.Event) -> Connector:
        """Called only after the previous task has returned, never for a preview."""
        async with self._operation:
            await asyncio.to_thread(self.native.release, keep_controller=True)
            await self._disconnect()
            try:
                return await self._connect(spec, stop)
            except BaseException:
                self._end_subscriptions()
                raise

    async def release_run(self) -> None:
        async with self._operation:
            try:
                await asyncio.to_thread(self.native.release, keep_controller=True)
            finally:
                self._running = False
                if not self._subscribers:
                    await self._disconnect()

    async def _subscribe(
        self,
        spec: DeviceSpec | None,
        subscription: Subscription,
        connection_id: str | None,
    ):
        async with self._operation:
            if spec is None:
                if (
                    not connection_id
                    or connection_id != self.connection_id
                    or self._closed
                ):
                    raise CoreError("STALE_CONNECTION")
            else:
                await self._connect(spec, self._close_requested)
            self._subscribers.add(subscription)
            if self._loop is None or self._loop.done():
                self._loop = asyncio.create_task(self._preview_loop())

    async def subscribe(
        self, spec: DeviceSpec | None, *, connection_id: str | None = None
    ) -> Subscription:
        subscription = Subscription(self)
        try:
            await finish_before_cancel(
                self._subscribe(spec, subscription, connection_id)
            )
        except asyncio.CancelledError:
            await subscription.close()
            raise
        return subscription

    async def unsubscribe(self, subscription: Subscription):
        if subscription.closed:
            return
        async with self._operation:
            subscription._end()
            self._subscribers.discard(subscription)
            if not self._subscribers:
                self._wake.set()
                self.latest = None
                if not self._running:
                    await self._disconnect()

    def _end_subscriptions(self):
        for subscriber in self._subscribers:
            subscriber._end()
        self._subscribers.clear()
        self._wake.set()
        self.latest = None

    async def _read(self) -> Frame:
        if not self.connection_id:
            raise CoreError("DEVICE_NOT_CONNECTED")
        image = await finish_before_cancel(asyncio.to_thread(_capture, self.native))
        self._number += 1
        return Frame(self.connection_id, self._number, time.monotonic(), image)

    async def capture(self, spec: DeviceSpec | None = None) -> Frame:
        """With no spec the caller must already have a connection. Never reconnect."""
        async with self._operation:
            try:
                if spec:
                    await finish_before_cancel(
                        self._connect(spec, self._close_requested)
                    )
                return await self._read()
            finally:
                if not self._running and not self._subscribers:
                    await finish_before_cancel(self._disconnect())

    async def snapshot(self) -> bytes | None:
        if not self.connection_id:
            return None
        try:
            frame = await self.capture()
            return await asyncio.to_thread(_encode, frame.image)
        except Exception:
            return None

    async def _preview_loop(self) -> None:
        failures = 0
        while self._subscribers:
            started = time.monotonic()
            async with self._operation:
                if not self._subscribers:
                    return
                try:
                    self.latest = await self._read()
                    failures = 0
                    for subscriber in self._subscribers:
                        subscriber._changed.set()
                except Exception:
                    self.latest = None
                    failures += 1
                    if failures >= 3:
                        self._end_subscriptions()
                        self.emit("preview_failed", connection_id=self.connection_id)
                        if not self._running:
                            await self._disconnect()
                        return
            self._wake.clear()
            delay = 1 / max(1, self.fps) - (time.monotonic() - started)
            if delay > 0:
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=delay)
                except TimeoutError:
                    pass
            else:
                await asyncio.sleep(0)

    async def click(self, connection_id: str, x: int, y: int) -> bool:
        async with self._operation:
            if self._running:
                raise CoreError("DEVICE_BUSY")
            if not self.latest or connection_id != self.connection_id:
                raise CoreError("STALE_FRAME")
            width, height = self.latest.size
            if not (0 <= x < width and 0 <= y < height):
                raise CoreError("INVALID_COORDINATES")
            return await finish_before_cancel(
                asyncio.to_thread(self.native.click, x, y)
            )

    async def close(self) -> None:
        self._closed = True
        self._close_requested.set()
        async with self._operation:
            self._end_subscriptions()
            if not self._running:
                await finish_before_cancel(self._disconnect())
        if self._loop:
            await self._loop
