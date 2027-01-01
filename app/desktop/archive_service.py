"""Own background I/O through shutdown. Deliver results on the Qt thread."""

import asyncio
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from app.desktop.log_archive import (
    ArchiveCancelled,
    ArchiveRequest,
    ArchiveResult,
    LogZipPreview,
    clean_debug_files,
    package,
    preview,
)
from app.utils.logger import logger
from app.utils.maafw_version import maafw_manages_debug_images


class _Results(QObject):
    progress = Signal(object, int, int, str)
    done = Signal(object, object)


class _Work(QRunnable):
    def __init__(self, results, root, operation, data):
        super().__init__()
        self.results = results
        self.root = root
        self.operation = operation
        self.data = data
        self.cancel = Event()

    def progress(self, current, total, name):
        self.results.progress.emit(self.cancel, current, total, name)

    def run(self):
        try:
            if self.operation == "cleanup":
                clean_debug_files(self.root, self.data)
                return
            if self.operation == "preview":
                result = preview(self.root, self.data, self.cancel)
            else:
                result = package(self.root, self.data, self.cancel, self.progress)
        except ArchiveCancelled:
            result = ArchiveResult(reason="cancelled")
        except Exception as exc:  # noqa: BLE001 - finish the request even for a faulty archive
            logger.exception("日志归档失败")
            result = ArchiveResult(reason="failed", detail=str(exc))
        self.results.done.emit(self.cancel, result)


class ArchiveService(QObject):
    preview_ready = Signal(int, object)
    progress = Signal(int, int, str)
    finished = Signal(object)

    def __init__(self, root: Path, parent=None):
        super().__init__(parent)
        self.root = root
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._results = _Results(self)
        self._results.progress.connect(self._progress)
        self._results.done.connect(self._done)
        self._closed = False
        self._cleaned = False
        self._preview = None
        self._packaging = None

    @property
    def running(self):
        return self._packaging is not None

    def cleanup(self):
        if not self._cleaned and not self._closed:
            self._cleaned = True
            self._pool.start(
                _Work(self._results, self.root, "cleanup", maafw_manages_debug_images())
            )

    def cancel_preview(self):
        if self._preview is not None:
            self._preview.set()
            self._preview = None

    def preview(self, sequence: int, request: ArchiveRequest):
        if self._closed or self.running:
            return
        self.cancel_preview()
        work = _Work(self._results, self.root, "preview", request)
        self._preview = work.cancel
        self._sequence = sequence
        self._pool.start(work)

    def start(self, request: ArchiveRequest):
        if self._closed or self.running:
            return False
        self.cancel_preview()
        work = _Work(self._results, self.root, "package", request)
        self._packaging = work.cancel
        self._pool.start(work)
        return True

    def cancel(self):
        if self._packaging is not None:
            self._packaging.set()

    @Slot(object, int, int, str)
    def _progress(self, token, current, total, name):
        if token is self._packaging and not token.is_set():
            self.progress.emit(current, total, name)

    @Slot(object, object)
    def _done(self, token, result):
        if token is self._preview:
            self._preview = None
            self.preview_ready.emit(
                self._sequence,
                result if isinstance(result, LogZipPreview) else LogZipPreview(),
            )
        elif token is self._packaging:
            self._packaging = None
            if not self._closed:
                self.finished.emit(result)

    async def close(self):
        self._closed = True
        self.cancel_preview()
        self.cancel()
        while not self._pool.waitForDone(0):
            await asyncio.sleep(0.02)
        self._packaging = None
