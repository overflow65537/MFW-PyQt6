"""Ownership and termination of update operations on the desktop thread."""

import asyncio
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from app.common.config import cfg
from app.desktop.contracts import (
    UpdateKind,
    UpdateOutcome,
    UpdateResult,
    UpdateSource,
    UpdateTarget,
)
from app.utils.logger import logger
from app.utils.update import MultiResourceUpdate, Update


class _Operation(QObject):
    """One receiver per worker, so late events can never complete a successor."""

    def __init__(self, owner, worker):
        super().__init__(owner)
        self.owner = owner
        self.worker = worker
        self.target = worker.target
        self.cancel_requested = False
        self.result = None
        self.files_released = False
        self.thread_finished = False
        self.completed = False
        worker.progress.connect(self.progress)
        worker.notice.connect(self.notice)
        worker.reported.connect(self.report)
        worker.released.connect(self.release)
        worker.finished.connect(self.finish)

    def start(self):
        try:
            self.worker.start()
        except Exception as exc:  # noqa: BLE001 - settle failed thread creation
            logger.exception("启动更新器失败")
            self.result = UpdateResult(self.target, UpdateOutcome.FAILED, str(exc))
            self.files_released = self.thread_finished = True
            QTimer.singleShot(0, self, self.check_done)

    def cancel(self):
        if self.cancel_requested or self.completed:
            return False
        self.cancel_requested = True
        self.worker.stop()
        self.owner.cancelling.emit(self.target)
        return True

    @Slot(object, object)
    def progress(self, done, total):
        if not self.completed and not self.cancel_requested:
            self.owner.progress.emit(self.target, done, total)

    @Slot(str, str)
    def notice(self, level, message):
        if not self.completed and not self.owner.closing:
            self.owner.notice.emit(level, message)

    @Slot(object)
    def report(self, result):
        if not self.result and result.target == self.target:
            self.result = result
            self.check_done()

    @Slot()
    def release(self):
        self.files_released = True
        self.check_done()

    @Slot()
    def finish(self):
        if self.completed:
            return
        # Qt may still be running thread-local destructors after finished().
        if not self.worker.wait(0):
            QTimer.singleShot(10, self, self.finish)
            return
        self.thread_finished = True
        self.check_done()

    def check_done(self):
        if self.completed or not self.thread_finished:
            return
        if not (self.files_released or self.worker.files_released):
            return
        result = self.result or self.worker.result
        if result is None or result.target != self.target:
            logger.error("更新器异常退出，未给出结果 %s", self.target.operation_id)
            result = UpdateResult(
                self.target,
                UpdateOutcome.FAILED,
                self.tr("Update ended without a result"),
            )
            self.notice("error", result.message)
        self.completed = True
        self.owner.finish(result)
        self.worker.deleteLater()
        self.deleteLater()


class UpdateService(QObject):
    progress = Signal(object, object, object)
    cancelling = Signal(object)
    completed = Signal(object)
    notice = Signal(str, str)

    def __init__(self, configs, tasks):
        super().__init__()
        self.configs = configs
        self.tasks = tasks
        self._operations: dict[str, _Operation] = {}
        self.closing = False
        self.unavailable: dict[Path, Path] = {}

    @property
    def active(self):
        return tuple(job.target for job in self._operations.values())

    def application(self, source: UpdateSource):
        config = self.configs.get_current_config()
        bundle = self.configs.get_bundle_info_for_config(config)
        kind = (
            UpdateKind.APPLICATION
            if cfg.get(cfg.multi_resource_adaptation)
            else UpdateKind.PROJECT
        )
        return self._submit(
            source,
            kind,
            config.bundle,
            bundle["path"] if bundle else Path.cwd(),
            self.tasks.interface,
            quiet=False,
        )

    def bundle(self, source, name, directory, interface, *, quiet=False):
        return self._submit(
            source, UpdateKind.BUNDLE, name, directory, interface, quiet=quiet
        )

    def _submit(self, source, kind, name, directory, interface, *, quiet):
        if self.closing:
            return None
        target = UpdateTarget(
            uuid4().hex,
            source,
            kind,
            self.configs.current_config_id,
            str(name or ""),
            Path(directory).resolve(),
            str(interface.get("name", "")),
            str(interface.get("version", "")),
        )
        factory = MultiResourceUpdate if kind == UpdateKind.BUNDLE else Update
        operation = _Operation(self, factory(target, deepcopy(interface), quiet=quiet))
        self._operations[target.operation_id] = operation
        operation.start()
        return target

    def cancel(self, operation_id: str) -> bool:
        operation = self._operations.get(operation_id)
        return bool(operation and operation.cancel())

    def finish(self, result: UpdateResult):
        if not self._operations.pop(result.target.operation_id, None):
            return
        if result.recovery:
            self.unavailable[result.target.directory] = result.recovery
        self.completed.emit(result)

    def begin_shutdown(self):
        self.closing = True
        for target in self.active:
            self.cancel(target.operation_id)

    async def close(self):
        self.begin_shutdown()
        while self._operations:
            for operation in tuple(self._operations.values()):
                if operation.worker.isFinished():
                    operation.finish()
            if self._operations:
                await asyncio.sleep(0.02)
