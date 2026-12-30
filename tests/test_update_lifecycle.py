"""An update finishes after its own result, thread and resources settle."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from app.desktop.contracts import UpdateOutcome, UpdateResult, UpdateSource
from app.desktop.updates import UpdateService
from app.utils.update import Update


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


@pytest.fixture
def workers(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    configs = Mock(current_config_id="A")
    configs.get_current_config.return_value.bundle = "first"
    configs.get_bundle_info_for_config.return_value = {"path": str(tmp_path / "data")}
    tasks = SimpleNamespace(interface={"name": "project", "version": "v1"})
    service = UpdateService(configs, tasks)
    created = []

    def create(*args, **kwargs):
        worker = Worker(*args, **kwargs)
        created.append(worker)
        return worker

    monkeypatch.setattr("app.desktop.updates.Update", create)
    monkeypatch.setattr("app.desktop.updates.MultiResourceUpdate", create)
    yield service, created
    app.processEvents()


def test_cancelling_twice_keeps_the_original_worker_until_files_released(
    workers, tmp_path
):
    service, created = workers
    results, cancelling, progress = [], [], []
    service.completed.connect(results.append)
    service.cancelling.connect(cancelling.append)
    service.progress.connect(lambda *values: progress.append(values))
    target = service.application(UpdateSource.MANUAL)
    (worker,) = created
    service.configs.current_config_id = "B"
    service.tasks.interface["version"] = "v2"
    worker.progress.emit(42, 2**34)
    assert progress == [(target, 42, 2**34)]
    assert target.config_id == "A" and target.directory == tmp_path / "data"
    assert worker.interface["version"] == "v1"
    assert service.cancel(target.operation_id)
    assert not service.cancel(target.operation_id)
    assert cancelling == [target]
    worker.stop.assert_called_once()
    # Too late to cancel. It is the worker's outcome, not stop(), that matters.
    result = UpdateResult(target, UpdateOutcome.APPLIED)
    worker.reported.emit(result)
    worker.reported.emit(result)
    worker.finished.emit()
    assert service.active == (target,) and not results
    worker.released.emit()
    worker.finished.emit()
    worker.released.emit()
    worker.reported.emit(result)
    assert not service.active and results == [result]


@pytest.mark.parametrize("reported", [False, True])
def test_thread_exit_reads_durable_result_or_reports_failure(workers, reported):
    service, created = workers
    results = []
    service.completed.connect(results.append)
    target = service.application(UpdateSource.CHECK)
    (worker,) = created
    worker.files_released = True
    if reported:
        worker.result = UpdateResult(target, UpdateOutcome.CURRENT)
    worker.finished.emit()
    (result,) = results
    assert result.target == target
    assert result.outcome == (
        UpdateOutcome.CURRENT if reported else UpdateOutcome.FAILED
    )
    assert not service.active


def test_shutdown_refuses_more_work_and_waits_for_actual_thread_exit(workers):
    service, created = workers
    target = service.application(UpdateSource.MANUAL)
    (worker,) = created
    worker.released.emit()
    worker.reported.emit(UpdateResult(target, UpdateOutcome.CANCELLED))
    worker.wait.return_value = False
    worker.finished.emit()

    async def close():
        service.begin_shutdown()
        assert service.application(UpdateSource.MANUAL) is None
        waiting = asyncio.create_task(service.close())
        await asyncio.sleep(0.04)
        assert not waiting.done()
        worker.stop.assert_called_once()
        worker.wait.return_value = True
        worker.isFinished.return_value = True
        await asyncio.wait_for(waiting, 1)
        assert not service.active

    asyncio.run(close())


def test_partial_rollback_marks_affected_directory_only(workers, tmp_path):
    service, created = workers
    target = service.bundle(UpdateSource.MANUAL, "A", tmp_path / "a", {})
    (worker,) = created
    backup = tmp_path / "backup"
    worker.reported.emit(UpdateResult(target, UpdateOutcome.FAILED, recovery=backup))
    worker.released.emit()
    worker.finished.emit()
    assert service.unavailable == {tmp_path / "a": backup}


def test_real_worker_cancel_before_start_does_not_download(workers):
    service, _ = workers
    target = service.application(UpdateSource.MANUAL)
    worker = Update(target, {})
    worker.check_update = Mock()
    worker.stop()
    assert worker.result is None
    worker.run()
    assert worker.result.outcome == UpdateOutcome.CANCELLED
    assert worker.files_released
    worker.check_update.assert_not_called()
