"""Bind the two preview surfaces to exactly one subscription at a time."""

import asyncio
import logging

from PySide6.QtCore import QObject, QTimer, Signal, Slot

logger = logging.getLogger(__name__)


class _Binding(QObject):
    """Each activation has a distinct receiver, including a return to the same ID."""

    def __init__(self, controls):
        super().__init__(controls)
        self.controls = controls
        self.state = controls.runtime.monitor
        self.session = controls.factory(
            controls.runtime.preview(), on_frame=self.capture, on_ended=self.ended
        )
        self.connections = (
            self.state.ready_changed.connect(self.ready),
            self.state.roi_changed.connect(self.roi),
            self.state.frame_cleared.connect(self.clear),
        )
        self.starting = None
        self.stopping = None
        self.auto = False
        self.resume = False

    @property
    def active(self):
        return self.controls.current is self

    def detach(self):
        for connection in self.connections:
            QObject.disconnect(connection)
        self.stop()
        self.deleteLater()

    @Slot()
    def ready(self):
        if not self.active:
            return
        enabled = self.state.ready and self.controls.auto_enabled
        if self.stopping:
            self.resume = enabled
        elif enabled:
            self.start(auto=True)
        elif self.auto:
            self.stop()

    @Slot(object)
    def roi(self, payload):
        if self.active:
            self.controls.roi_changed.emit(payload)

    @Slot()
    def clear(self):
        if self.active:
            self.controls.cleared.emit()

    def capture(self, image):
        if self.active and not self.stopping:
            frame = self.session.frame
            accepted = self.state.update_frame(
                image, connection_id=frame.connection_id if frame is not None else None
            )
            if accepted and self.active:
                self.controls.image_changed.emit(image)

    def ended(self):
        if self.active and not self.stopping:
            self.state.clear()
            self.controls.changed.emit()

    def start(self, *, auto):
        if not self.active or self.controls.busy or self.session.monitoring_active:
            return
        self.auto = auto
        self.starting = self.controls.track(self._start())
        self.controls.changed.emit()

    async def _start(self):
        try:
            if not self.active or self.stopping:
                return
            ok = await self.session.start(auto=self.auto)
            if ok and self.active and not self.auto and not self.stopping:
                self.controls.started.emit()
        except (RuntimeError, OSError, ValueError) as exc:
            if self.active and not self.stopping:
                logger.warning("Could not start preview: %s", exc)
                if not self.auto:
                    self.controls.failed.emit(str(exc))
        finally:
            self.starting = None
            if self.active:
                self.controls.changed.emit()

    def stop(self):
        self.state.invalidate_log_frame()
        if self.stopping or not (self.starting or self.session.monitoring_active):
            return
        self.stopping = self.controls.track(self._stop())
        if self.active:
            self.controls.changed.emit()

    async def _stop(self):
        try:
            # stop invalidates pending subscribe before waiting for its release.
            await self.session.stop()
            if self.starting:
                await self.starting
        finally:
            self.stopping = None
            if self.active:
                self.state.clear()
                self.controls.changed.emit()
                if self.resume:
                    self.resume = False
                    self.ready()

    async def click(self, frame, x, y):
        if self.active and not self.stopping:
            try:
                await self.session.click(frame, x, y)
            except (RuntimeError, OSError, ValueError) as exc:
                if self.active:
                    self.controls.click_failed.emit(str(exc))


class MonitorControls(QObject):
    changed = Signal()
    cleared = Signal()
    image_changed = Signal(object)
    roi_changed = Signal(object)
    started = Signal()
    failed = Signal(str)
    click_failed = Signal(str)

    def __init__(self, runtime, signals, factory, *, auto, parent=None):
        super().__init__(parent)
        self.runtime = runtime
        self.factory = factory
        self.auto_enabled = auto
        self.current = None
        self._closed = False
        self._pending = set()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.start_manual)
        signals.active_runtime_changed.connect(self.bind)
        if parent is not None:
            parent.destroyed.connect(self.shutdown)

    @property
    def monitor(self):
        return self.current.state if self.current else None

    @property
    def running(self):
        return bool(self.current and self.current.session.monitoring_active)

    @property
    def frame(self):
        return self.current.session.frame if self.current else None

    @property
    def starting(self):
        return bool(
            self.current and self.current.starting and not self.current.stopping
        )

    @property
    def waiting_for_frame(self):
        """The manual debounce, subscription and first frame share one wait."""
        return bool(
            self.current
            and not self.current.stopping
            and self.frame is None
            and (self._timer.isActive() or self.starting or self.running)
        )

    @property
    def busy(self):
        return (
            self._closed
            or self._timer.isActive()
            or bool(self.current and (self.current.starting or self.current.stopping))
        )

    def track(self, operation):
        task = asyncio.create_task(operation)
        self._pending.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task):
        self._pending.discard(task)
        if not task.cancelled() and (error := task.exception()):
            logger.error("Preview operation failed", exc_info=error)

    @Slot()
    def bind(self):
        if self._closed or self.monitor is self.runtime.monitor:
            return
        self._detach()
        self.current = _Binding(self)
        self.cleared.emit()
        monitor = self.current.state
        if roi := monitor.latest_roi:
            self.roi_changed.emit(roi)
        image = monitor.latest_frame
        if image is not None:
            self.image_changed.emit(image)
        self.changed.emit()
        self.current.ready()

    @Slot(bool)
    def set_auto(self, enabled):
        self.auto_enabled = enabled
        if self.current:
            self.current.ready()

    @Slot()
    def toggle(self):
        if self.busy or not self.current:
            return
        if self.running:
            self.current.stop()
        else:
            self._timer.start(150)
            self.changed.emit()

    @Slot()
    def start_manual(self):
        if self.current:
            self.current.start(auto=False)

    def click(self, frame, x, y):
        if self.current and frame is not None and frame is self.frame and not self.busy:
            self.track(self.current.click(frame, x, y))

    def _detach(self):
        self._timer.stop()
        if self.current:
            previous, self.current = self.current, None
            previous.detach()

    @Slot()
    def shutdown(self):
        if not self._closed:
            self._closed = True
            self._detach()

    async def close(self):
        self.shutdown()
        while self._pending:
            await asyncio.wait(tuple(self._pending))
