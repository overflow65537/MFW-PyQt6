"""Deterministic update worker with independent result, lock and thread events."""

from unittest.mock import Mock

from PySide6.QtCore import QObject, Signal

from app.desktop.contracts import UpdateResult


class Worker(QObject):
    progress = Signal(object, object)
    notice = Signal(str, str)
    reported = Signal(object)
    released = Signal()
    finished = Signal()

    def __init__(self, target, interface, **_):
        super().__init__()
        self.target = target
        self.interface = interface
        self.files_released = False
        self.result = None
        self.start = Mock()
        self.stop = Mock()
        self.wait = Mock(return_value=True)
        self.isFinished = Mock(return_value=False)


def complete(worker, outcome, message=""):
    result = UpdateResult(worker.target, outcome, message)
    worker.reported.emit(result)
    worker.released.emit()
    worker.finished.emit()
    return result
