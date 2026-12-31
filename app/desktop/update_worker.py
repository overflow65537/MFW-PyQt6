"""One thread adapts an immutable operation to Qt signals."""

from threading import Event

from PySide6.QtCore import QThread, Signal

from app.update import engine
from app.update.models import UpdateOutcome, UpdateRequest, UpdateResult, UpdateSource
from app.utils.logger import logger

from .update_messages import describe


class UpdateWorker(QThread):
    progress = Signal(object)
    reported = Signal(object)
    released = Signal()

    def __init__(self, request: UpdateRequest):
        super().__init__()
        self.request = request
        self.target = request.target
        self.result: UpdateResult | None = None
        self.files_released = False
        self._stopped = Event()

    def stop(self):
        self._stopped.set()

    def run(self):
        try:
            if self.target.source == UpdateSource.CHECK:
                result = engine.check(self.request, cancelled=self._stopped.is_set)
            else:
                result = engine.update(
                    self.request,
                    cancelled=self._stopped.is_set,
                    progress=self.progress.emit,
                )
            self.result = describe(result)
        except Exception as exc:  # noqa: BLE001 - do not expose raw transport exceptions
            logger.error("更新异常 %s %s", self.target.operation_id, type(exc).__name__)
            self.result = UpdateResult(
                self.target, UpdateOutcome.FAILED, self.tr("Failed to update")
            )
        finally:
            self.files_released = True
            if self.result:
                self.reported.emit(self.result)
            self.released.emit()
