"""Device discovery owns the thread policy. Workers never retain a widget."""

import re
from dataclasses import dataclass

from PySide6.QtCore import (
    QCoreApplication,
    QObject,
    QRunnable,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
    Slot,
)

from app.common.constants import _CONTROLLER_
from app.core.device.discovery import discover_devices
from app.desktop.contracts import ControllerProfile, FormTarget
from app.utils.controller_utils import should_search_desktop_windows_on_ui_thread
from app.utils.logger import logger


@dataclass(frozen=True, slots=True)
class _Request:
    target: FormTarget
    kind: str
    serial: int

    @property
    def discovery_type(self):
        return "win32" if self.kind == "gamepad" else self.kind


class _Delivery(QObject):
    completed = Signal(object, object)


def _matches(key, text):
    try:
        return not key or re.search(key, str(text or "")) is not None
    except re.error:
        logger.warning("Invalid window filter")
        return True


class _Discovery(QRunnable):
    def __init__(self, request, profile, delivery):
        super().__init__()
        self.request = request
        self.profile = profile
        self.delivery = delivery

    def run(self):
        kind = self.request.discovery_type
        unknown = QCoreApplication.translate("DeviceFinderWidget", "Unknown Window")
        try:
            devices = discover_devices(kind, unknown)
            if kind == "win32":
                devices = {
                    name: item
                    for name, item in devices.items()
                    if _matches(self.profile.class_regex, item.get("class_name"))
                    and _matches(self.profile.window_regex, item.get("window_name"))
                }
            elif kind == "macos":
                devices = {
                    name: item
                    for name, item in devices.items()
                    if _matches(self.profile.title_regex, item.get("window_name"))
                }
        except Exception:  # noqa: BLE001 - native enumeration errors are recoverable
            logger.exception("Device enumeration failed for %s", kind)
            devices = {}
        self.deliver(devices)

    def deliver(self, result):
        self.delivery.completed.emit(self.request, result)


def _submit(job):
    QThreadPool.globalInstance().start(job)


class DeviceSearch(QObject):
    finished = Signal(object)

    def __init__(self, accepts, parent=None):
        super().__init__(parent)
        self._accepts = accepts
        self._active = None
        self._serial = 0
        # A pending worker keeps only the relay alive. Deleting the search
        # unregisters its Qt slot even when native enumeration cannot be cancelled.
        self._delivery = _Delivery()
        self._delivery.completed.connect(
            self._finish, Qt.ConnectionType.QueuedConnection
        )

    def cancel(self):
        self._active = None

    def start(self, target: FormTarget, profile: ControllerProfile):
        if (
            target.task_id != _CONTROLLER_
            or target.controller != profile.name
            or not self._accepts(target)
        ):
            return False
        self._serial += 1
        request = _Request(target, profile.kind, self._serial)
        self._active = request
        job = _Discovery(request, profile, self._delivery)
        if should_search_desktop_windows_on_ui_thread(request.discovery_type):
            # GetWindowText can send messages back to our own windows.
            QTimer.singleShot(0, self, lambda: self._run_window_search(job))
        else:
            _submit(job)
        return True

    def _run_window_search(self, job):
        if self._active == job.request and self._accepts(job.request.target):
            job.run()

    @Slot(object, object)
    def _finish(self, request, devices):
        if self._active != request or not self._accepts(request.target):
            return
        self._active = None
        self.finished.emit(devices)
