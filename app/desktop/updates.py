"""Ownership and termination of update operations on the desktop thread."""

import asyncio
from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from app.common.config import cfg
from app.desktop.contracts import (
    UpdateBatch,
    UpdateKind,
    UpdateOutcome,
    UpdateProgress,
    UpdateResult,
    UpdateSource,
    UpdateTarget,
)
from app.desktop.update_request import prepare_request
from app.update.models import UpdateRequest
from app.utils.local_update import AttemptsExceeded, pending_update
from app.utils.logger import logger
from app.utils.release_notes import ensure_release_note, save_release_note
from app.utils.update import MultiResourceUpdate, Update
from app.utils.version_policy import version_disallows_auto_update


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
        self._drain = QTimer(self)
        self._drain.setSingleShot(True)
        self._drain.timeout.connect(self.finish)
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
            self._drain.start(10)
            return
        self._drain.stop()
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
        self.owner._finish(result)
        self.worker.deleteLater()
        self.deleteLater()


@dataclass(slots=True)
class _Request:
    target: UpdateTarget
    interface: dict
    snapshot: UpdateRequest
    cancelled: bool = False


@dataclass(slots=True)
class _Batch:
    batch_id: str
    kind: UpdateKind
    source: UpdateSource
    requests: deque[_Request]
    multiple: bool = False
    results: list[UpdateResult] = field(default_factory=list)
    skipped: tuple[str, ...] = ()


class UpdateService(QObject):
    """One FIFO across application, resource, background and drag/drop requests."""

    progress = Signal(object, object, object)
    changed = Signal()
    completed = Signal(object)
    batch_finished = Signal(object)
    install_requested = Signal()
    notice = Signal(str, str)

    def __init__(self, configs, tasks, *, refresh=None):
        super().__init__()
        self.configs = configs
        self.tasks = tasks
        self.refresh = refresh
        self._batches: deque[_Batch] = deque()
        self._current: _Operation | None = None
        self._transferring = False
        self._received = self._total = 0
        self._restart = None
        self.closing = False
        self.migrating = False
        self.unavailable: dict[Path, Path] = {}
        self._versions: dict[tuple[UpdateKind, Path, str], UpdateResult] = {}
        self.progress.connect(self._record_progress)

    def pending(self):
        try:
            return pending_update()
        except AttemptsExceeded:
            self.notice.emit(
                "warning",
                self.tr(
                    "Update failed too many times, local update package has been cleared."
                ),
            )
        except OSError as exc:
            self.notice.emit("error", str(exc))
        return None

    @property
    def busy(self):
        return bool(self._restart or self._batches or self.closing)

    def occupies(self, *directories):
        return self.closing or self.migrating or bool(self._restart) or any(
            item.directory in directories for item in self.active
        )

    @property
    def active(self):
        return tuple(
            request.target for batch in self._batches for request in batch.requests
        )

    @property
    def progress_snapshot(self):
        return tuple(
            UpdateProgress(
                request.target,
                active=self._current is not None
                and request.target == self._current.target,
                cancelling=request.cancelled,
                received=self._received
                if self._current and request.target == self._current.target
                else 0,
                total=self._total
                if self._current and request.target == self._current.target
                else 0,
            )
            for batch in self._batches
            for request in batch.requests
        )

    def _record_progress(self, target, received, total):
        if self._current and self._current.target == target:
            self._received, self._total = received, total
            self.changed.emit()

    def version(self, directory, version, *, kind=UpdateKind.BUNDLE):
        return self._versions.get((kind, Path(directory).resolve(), str(version)))

    def _request(self, batch_id, source, kind, name, directory, interface, local=None):
        target = UpdateTarget(
            uuid4().hex,
            source,
            kind,
            self.configs.current_config_id,
            str(name or ""),
            Path(directory).resolve(),
            str(interface.get("name", "")),
            str(interface.get("version", "")),
            batch_id,
        )
        return _Request(target, deepcopy(interface), prepare_request(target, interface, local=local))

    def drop(self, package):
        if self._restart or any(
            t.source != UpdateSource.CHECK and t.kind != UpdateKind.BUNDLE
            for t in self.active
        ):
            self.notice.emit("warning", self.tr("Update is already running"))
            return False
        return bool(self.application(UpdateSource.DROP, Path(package)))

    def application(self, source: UpdateSource, local_package=None, *, batch_id=None):
        if self.closing or self.migrating:
            return None
        config = self.configs.get_current_config()
        bundle = self.configs.get_bundle_info_for_config(config)
        kind = (
            UpdateKind.APPLICATION
            if cfg.get(cfg.multi_resource_adaptation)
            else UpdateKind.PROJECT
        )
        directory = bundle["path"] if bundle else Path.cwd()
        interface = self.tasks.interface
        if kind == UpdateKind.APPLICATION:
            from app.common.__version__ import __version__

            directory = Path.cwd()
            interface = {"name": "MFW-PyQt6", "version": __version__}
        request = self._request(
            batch_id or uuid4().hex,
            source,
            kind,
            config.bundle,
            directory,
            interface,
            local_package,
        )
        return self._single(request)

    def bundle(self, source, name, directory, interface):
        return self._single(
            self._request(
                uuid4().hex, source, UpdateKind.BUNDLE, name, directory, interface
            )
        )

    def _single(self, request):
        if self.closing or self.migrating:
            return None
        target = request.target
        if target.source == UpdateSource.CHECK:
            for previous in self.active:
                if (
                    previous.kind == target.kind
                    and previous.directory == target.directory
                    and previous.source == UpdateSource.CHECK
                    and previous.version == target.version
                ):
                    return previous
        self._batches.append(
            _Batch(target.batch_id, target.kind, target.source, deque([request]))
        )
        self._pump()
        return target

    def bundles(self, source: UpdateSource, entries, *, batch_id=None):
        if self.closing or self.migrating:
            return None
        batch_id = batch_id or uuid4().hex
        requests = deque()
        skipped = []
        seen = set()
        for name, directory, interface in entries:
            directory = Path(directory).resolve()
            version = str(interface.get("version", ""))
            previous = self.version(directory, version)
            if (
                not interface
                or directory in seen
                or (
                    source == UpdateSource.STARTUP
                    and version_disallows_auto_update(version)
                )
                or (previous and previous.outcome == UpdateOutcome.CURRENT)
            ):
                skipped.append(name)
                continue
            seen.add(directory)
            requests.append(
                self._request(
                    batch_id, source, UpdateKind.BUNDLE, name, directory, interface
                )
            )
        self._batches.append(
            _Batch(
                batch_id,
                UpdateKind.BUNDLE,
                source,
                requests,
                True,
                skipped=tuple(skipped),
            )
        )
        if requests:
            self._pump()
        else:
            QTimer.singleShot(0, self, self._pump)
        return batch_id

    def _pump(self):
        if self._transferring:
            return
        self._transferring = True
        try:
            while self._batches and not self._current and not self._restart:
                batch = self._batches[0]
                if not batch.requests:
                    self._finish_batch()
                    continue
                request = batch.requests[0]
                target = request.target
                if self.closing or request.cancelled:
                    self._record(UpdateResult(target, UpdateOutcome.CANCELLED))
                    continue
                factory = (
                    MultiResourceUpdate if target.kind == UpdateKind.BUNDLE else Update
                )
                try:
                    worker = factory(
                        target, request.interface, quiet=batch.multiple, request=request.snapshot
                    )
                    self._current = _Operation(self, worker)
                except Exception as exc:  # noqa: BLE001 - settle the item on construction failure
                    logger.exception("无法创建更新器")
                    self._record(UpdateResult(target, UpdateOutcome.FAILED, str(exc)))
                    continue
                self._received = self._total = 0
                self._current.start()
        finally:
            self._transferring = False
            self.changed.emit()

    def cancel(self, operation_id: str) -> bool:
        for batch in self._batches:
            for request in batch.requests:
                if (
                    request.target.operation_id == operation_id
                    and not request.cancelled
                ):
                    request.cancelled = True
                    if self._current and self._current.target == request.target:
                        self._current.cancel()
                    self.changed.emit()
                    return True
        return False

    def _finish(self, result: UpdateResult):
        if not self._current or self._current.target != result.target:
            return
        self._transferring = True
        try:
            expiry = result.cdk_status.expires if result.cdk_status else getattr(self._current.worker, "cdk_expiry", None)
            if isinstance(expiry, int):
                try:
                    cfg.set(cfg.cdk_expired_time, expiry)
                except (OSError, RuntimeError, ValueError):
                    logger.exception("无法保存更新服务过期时间")
            self._current = None
            self._record(result)
        finally:
            self._transferring = False
        self._pump()

    def _record(self, result):
        batch = self._batches[0]
        target = batch.requests.popleft().target
        if (
            result.outcome == UpdateOutcome.APPLIED
            and self.refresh
            and not self.closing
        ):
            try:
                self.refresh(target)
                self.unavailable.pop(target.directory, None)
                if not batch.multiple:
                    self.notice.emit("success", self.tr("Update applied successfully"))
            except Exception as exc:  # noqa: BLE001 - an invalid interface must not stall the queue
                logger.exception("更新后刷新失败 %s", target.directory)
                result = replace(
                    result,
                    outcome=UpdateOutcome.FAILED,
                    message=self.tr("Unable to reload {path}: {error}").format(
                        path=target.directory, error=exc
                    ),
                )
                self.unavailable[target.directory] = target.directory
                if not batch.multiple:
                    self.notice.emit("error", result.message)
        if result.recovery:
            self.unavailable[target.directory] = result.recovery
        if result.outcome in {UpdateOutcome.CURRENT, UpdateOutcome.AVAILABLE}:
            self._versions[(target.kind, target.directory, target.version)] = result
            if result.outcome == UpdateOutcome.AVAILABLE and result.release_note and result.version:
                save_release_note(target.project, result.version, result.release_note)
            elif result.outcome == UpdateOutcome.CURRENT and result.release_note and result.version == target.version:
                ensure_release_note(target.project, target.version, result.release_note)
        elif result.outcome == UpdateOutcome.APPLIED:
            self._versions.pop((target.kind, target.directory, target.version), None)
        if (
            result.outcome == UpdateOutcome.RESTART
            and target.kind != UpdateKind.BUNDLE
            and not self.closing
        ):
            self.hold_restart(target.operation_id)
        batch.results.append(result)
        self.completed.emit(result)
        if not batch.requests:
            self._finish_batch()

    def _finish_batch(self):
        batch = self._batches.popleft()
        summary = UpdateBatch(
            batch.batch_id,
            batch.kind,
            batch.source,
            tuple(batch.results),
            batch.skipped,
        )
        self.batch_finished.emit(summary)
        if self.closing or not batch.multiple:
            return
        errors = [
            f"{r.target.name}: {r.message}"
            for r in batch.results
            if r.outcome == UpdateOutcome.FAILED
        ]
        if errors:
            self.notice.emit("error", "\n".join(errors))
        elif batch.source == UpdateSource.MANUAL and not batch.results:
            self.notice.emit("info", self.tr("All bundles are up to date"))
        elif batch.source == UpdateSource.MANUAL and not any(
            r.outcome == UpdateOutcome.CANCELLED for r in batch.results
        ):
            self.notice.emit("success", self.tr("All updates completed"))

    def hold_restart(self, operation_id):
        self._restart = operation_id

    def resolve_restart(self, operation_id):
        if self._restart and self._restart == operation_id:
            self._restart = None
            self._pump()

    def begin_shutdown(self):
        if self.closing:
            return
        self.closing = True
        self._restart = None
        if self._current:
            self.cancel(self._current.target.operation_id)
        self._pump()

    async def close(self):
        self.begin_shutdown()
        while self._current:
            if self._current.worker.isFinished():
                self._current.finish()
            if self._current:
                await asyncio.sleep(0.02)
