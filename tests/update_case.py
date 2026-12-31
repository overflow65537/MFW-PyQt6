"""Deterministic update worker with independent result, lock and thread events."""

from unittest.mock import Mock

from PySide6.QtCore import QObject, Signal

from app.desktop.contracts import UpdateProgress, UpdateResult


class Worker(QObject):
    progress = Signal(object)
    reported = Signal(object)
    released = Signal()
    finished = Signal()

    def __init__(self, request):
        super().__init__()
        self.request = request
        self.target = request.target
        self.files_released = False
        self.result = None
        self.start = Mock()
        self.stop = Mock()
        self.wait = Mock(return_value=True)
        self.isFinished = Mock(return_value=False)

    def transfer(self, received, total, attempt=1):
        self.progress.emit(
            UpdateProgress(
                self.target,
                active=True,
                received=received,
                total=total,
                attempt=attempt,
            )
        )


def complete(worker, outcome, message="", **fields):
    result = UpdateResult(worker.target, outcome, message, **fields)
    worker.reported.emit(result)
    worker.released.emit()
    worker.finished.emit()
    return result
