"""An update finishes after its own result, thread and resources settle."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication
from update_case import Worker, complete

from app.common.config import cfg
from app.desktop.contracts import (
    CdkState,
    CdkStatus,
    UpdateKind,
    UpdateOutcome,
    UpdateResult,
    UpdateSource,
)
from app.desktop.update_request import prepare_request
from app.desktop.update_worker import UpdateWorker
from app.desktop.updates import UpdateService
from app.utils.release_notes import (
    latest_release_note,
    load_release_notes,
    release_note_path,
)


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

    monkeypatch.setattr("app.desktop.updates.UpdateWorker", create)
    yield service, created
    service.begin_shutdown()
    if service.active:
        complete(created[-1], UpdateOutcome.CANCELLED)
    service.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def test_shutdown_releases_update_settings_while_qt_is_alive(workers):
    from shiboken6 import isValid

    service, _ = workers
    state = service.state
    service.refresh = Mock()
    asyncio.run(service.close())
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(state)
    assert service.refresh is None
    asyncio.run(service.close())
    assert not service.active


def test_cancelling_twice_keeps_the_original_worker_until_files_released(
    workers, tmp_path
):
    service, created = workers
    results, progress = [], []
    service.completed.connect(results.append)
    service.progress.connect(lambda *values: progress.append(values))
    target = service.application(UpdateSource.MANUAL)
    (worker,) = created
    service.configs.current_config_id = "B"
    service.tasks.interface["version"] = "v2"
    worker.transfer(42, 2**34)
    assert progress == [(target, 42, 2**34)]
    assert target.config_id == "A" and target.directory == tmp_path / "data"
    assert worker.request.target.version == "v1"
    assert service.cancel(target.operation_id)
    assert not service.cancel(target.operation_id)
    (state,) = service.progress_snapshot
    assert state.target == target and state.cancelling and state.active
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
    worker = UpdateWorker(prepare_request(target, {}))
    network = Mock()
    worker.stop()
    initial = worker.result
    assert initial is None
    with patch("requests.get", network):
        worker.run()
    assert worker.result is not None
    assert worker.result.outcome == UpdateOutcome.CANCELLED
    assert worker.files_released
    network.assert_not_called()


def entries(tmp_path):
    return [
        (name, tmp_path / name, {"name": name, "version": "v1"}) for name in ("A", "B")
    ]


def test_mixed_queue_survives_rebuilding_a_page_and_late_result(workers, tmp_path):
    from PySide6.QtCore import QCoreApplication, QEvent

    from app.presentation.updates import UpdateViewModel

    service, created = workers
    batches, results = [], []
    service.batch_finished.connect(batches.append)
    service.completed.connect(results.append)
    first = service.application(UpdateSource.CHECK)
    batch_id = service.bundles(UpdateSource.MANUAL, entries(tmp_path))
    assert len(created) == 1
    page = QObject()
    model = UpdateViewModel(service, page)
    assert model.application is None
    assert not model.bundles["A"].progress.active
    (first_worker,) = created
    complete(first_worker, UpdateOutcome.CURRENT)
    assert len(created) == 2
    current = created[1]
    current.transfer(30, 100)
    assert model.bundles["A"].text == "30%"
    page.deleteLater()
    QCoreApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)
    rebuilt = UpdateViewModel(service)
    assert rebuilt.bundles["A"].text == "30%"
    row = rebuilt.bundles["A"]
    assert rebuilt.cancel(row)
    assert not rebuilt.bundles["A"].enabled
    first_worker.reported.emit(UpdateResult(first, UpdateOutcome.FAILED))
    first_worker.finished.emit()
    assert len(created) == 2
    current.reported.emit(UpdateResult(current.target, UpdateOutcome.CANCELLED))
    current.finished.emit()
    assert len(created) == 2
    current.released.emit()
    assert len(created) == 3
    assert list(rebuilt.bundles) == ["B"]
    assert not rebuilt.cancel(row)
    current.transfer(95, 100)
    assert rebuilt.bundles["B"].progress.received == 0
    complete(created[2], UpdateOutcome.APPLIED)
    assert not service.active
    assert [batch.batch_id for batch in batches] == [first.batch_id, batch_id]
    assert batches[1].results == tuple(results[1:])
    assert [r.outcome for r in results] == [
        UpdateOutcome.CURRENT,
        UpdateOutcome.CANCELLED,
        UpdateOutcome.APPLIED,
    ]
    assert not rebuilt.bundles


def test_restart_choice_pauses_queue_until_matching_answer(workers, tmp_path):
    service, created = workers
    target = service.application(UpdateSource.STARTUP)
    service.bundles(UpdateSource.STARTUP, entries(tmp_path))
    complete(created[0], UpdateOutcome.RESTART)
    service.resolve_restart("previous")
    assert len(created) == 1
    service.resolve_restart(target.operation_id)
    assert len(created) == 2
    service.resolve_restart(target.operation_id)
    complete(created[1], UpdateOutcome.RESTART)
    assert len(created) == 3
    complete(created[2], UpdateOutcome.CURRENT)
    assert not service.active


def test_refresh_and_queued_cancellation_before_advancing(workers, tmp_path):
    service, created = workers
    completed = []
    service.batch_finished.connect(completed.append)
    service.bundles(UpdateSource.MANUAL, entries(tmp_path))
    first, queued = service.active
    assert service.cancel(queued.operation_id)

    def refresh(target):
        assert target == first
        assert len(created) == 1
        raise OSError("interface not readable")

    service.refresh = refresh
    complete(created[0], UpdateOutcome.APPLIED)
    (batch,) = completed
    failed, cancelled = batch.results
    assert failed.outcome == UpdateOutcome.FAILED and "interface" in failed.message
    assert cancelled.outcome == UpdateOutcome.CANCELLED
    assert len(created) == 1


def test_empty_batch_announced_once_after_submission(workers):
    service, created = workers
    batches = []
    service.batch_finished.connect(batches.append)
    batch_id = service.bundles(UpdateSource.STARTUP, [])
    QApplication.processEvents()
    (batch,) = batches
    assert batch.batch_id == batch_id and not batch.results
    assert not created


def test_shutdown_mid_batch_never_starts_successor(workers, tmp_path):
    service, created = workers
    summaries = []
    service.batch_finished.connect(summaries.append)
    service.bundles(UpdateSource.MANUAL, entries(tmp_path))
    service.begin_shutdown()
    complete(created[0], UpdateOutcome.CANCELLED)
    asyncio.run(service.close())
    assert len(created) == 1
    (batch,) = summaries
    assert len(batch.results) == 2
    assert all(result.outcome == UpdateOutcome.CANCELLED for result in batch.results)


def test_bundle_list_single_update_cancel_and_recreate(editor, workers, monkeypatch):
    from PySide6.QtCore import QCoreApplication, QEvent

    from app.view.bundle_interface.bundle_interface import BundleInterface

    c, _, _ = editor
    _, created = workers
    from app.common.config import cfg

    read = cfg.get
    monkeypatch.setattr(
        cfg,
        "get",
        lambda item: True if item is cfg.multi_resource_adaptation else read(item),
    )
    page = BundleInterface(c)

    def first_row(widget):
        from app.view.bundle_interface.rows import BundleListItem

        row = widget.list_widget.itemWidget(widget.list_widget.item(0))
        assert isinstance(row, BundleListItem)
        return row

    first_row(page).update_button.click()
    (worker,) = created
    worker.transfer(31, 100)
    assert first_row(page).version_label.text() == "31%"
    page.deleteLater()
    QCoreApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)
    rebuilt = BundleInterface(c)
    assert first_row(rebuilt).version_label.text() == "31%"
    assert not first_row(rebuilt).delete_button.isEnabled()
    first_row(rebuilt).update_button.click()
    worker.stop.assert_called_once()
    assert not first_row(rebuilt).update_button.isEnabled()
    complete(worker, UpdateOutcome.CANCELLED)
    assert first_row(rebuilt).update_button.isEnabled()
    assert first_row(rebuilt).delete_button.isEnabled()
    assert first_row(rebuilt).version_label.text() == worker.target.version
    rebuilt.deleteLater()
    QCoreApplication.sendPostedEvents(rebuilt, QEvent.Type.DeferredDelete)


def test_aliases_are_checked_and_updated_once_per_directory(workers, tmp_path):
    service, created = workers
    folder = tmp_path / "a"
    info = {"name": "original", "version": "v1"}
    first = service.bundle(UpdateSource.CHECK, "old", folder, info)
    second = service.bundle(UpdateSource.CHECK, "renamed", folder / ".", info)
    assert first == second
    complete(created[0], UpdateOutcome.AVAILABLE)
    batches = []
    service.batch_finished.connect(batches.append)
    service.bundles(
        UpdateSource.MANUAL, [("old", folder, info), ("renamed", folder, info)]
    )
    complete(created[1], UpdateOutcome.APPLIED)
    assert len(created) == 2
    assert batches[0].skipped == ("renamed",)
    assert not service.active


@pytest.fixture
def settings(workers, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cfg._cfg, "file", tmp_path / "config.json")
    monkeypatch.setattr(
        "app.desktop.update_request.crypto_manager.decrypt_payload",
        lambda value: value.encode(),
    )
    values = {
        cfg.force_github: False,
        cfg.resource_update_channel: 2,
        cfg.Mcdk: "original",
        cfg.cdk_expired_time: -1,
        cfg.multi_resource_adaptation: False,
    }
    old = {key: cfg.get(key) for key in values}
    for key, value in values.items():
        cfg.set(key, value, save=False)
    yield workers
    for key, value in old.items():
        cfg.set(key, value, save=False)


def test_progress_never_moves_back_to_an_old_attempt(workers):
    service, created = workers
    target = service.application(UpdateSource.MANUAL)
    worker = created[0]
    worker.transfer(75, 100)
    worker.transfer(0, 0, attempt=2)
    worker.transfer(99, 100, attempt=1)
    (state,) = service.progress_snapshot
    assert state.attempt == 2 and state.received == state.total == 0
    worker.transfer(5, 10, attempt=2)
    assert service.progress_snapshot[0].received == 5
    assert service.cancel(target.operation_id)
    worker.transfer(6, 10, attempt=2)
    assert service.progress_snapshot[0].received == 5
    complete(worker, UpdateOutcome.CANCELLED)


@pytest.mark.parametrize("setting", ["force", "channel", "cdk"])
def test_settings_change_does_not_merge_or_publish_old_check(
    settings, tmp_path, setting
):
    service, created = settings
    service.tasks.interface.update(
        github="https://github.com/test/demo", mirrorchyan_rid="A"
    )
    published = []
    service.completed.connect(published.append)
    first = service.application(UpdateSource.CHECK)
    assert first == service.application(UpdateSource.CHECK)
    old = created[0].request
    assert old.cdk == "original"
    if setting == "force":
        cfg.set(cfg.force_github, True, save=False)
    elif setting == "channel":
        cfg.set(cfg.resource_update_channel, 1, save=False)
    else:
        cfg.set(cfg.Mcdk, "new", save=False)
    second = service.application(UpdateSource.CHECK)
    assert first != second and len(created) == 1
    status = CdkStatus(old.query.revision, "A", CdkState.VALID, 0, 2000000000)
    complete(
        created[0],
        UpdateOutcome.AVAILABLE,
        version="v9",
        release_note="stale",
        cdk_status=status,
    )
    assert published[0].stale
    assert service.state.cdk("A") is None
    assert cfg.get(cfg.cdk_expired_time) == -1
    assert not release_note_path("project", "v9").exists()
    assert (
        service.state.version(
            first.directory,
            "v1",
            kind=UpdateKind.PROJECT,
            interface=service.tasks.interface,
        )
        is None
    )
    current = created[1].request
    assert current.cdk == {"force": "", "channel": "original", "cdk": "new"}[setting]
    assert current.query.channel == ("beta" if setting == "channel" else "stable")
    complete(created[1], UpdateOutcome.AVAILABLE, version="v2", release_note="fresh")
    assert not published[-1].stale
    assert (
        service.state.version(
            first.directory,
            "v1",
            kind=UpdateKind.PROJECT,
            interface=service.tasks.interface,
        ).version
        == "v2"
    )
    assert release_note_path("project", "v2").read_text() == "fresh"
    assert (
        service.state.version(
            first.directory,
            "v1",
            kind=UpdateKind.PROJECT,
            interface={**service.tasks.interface, "mirrorchyan_rid": "other"},
        )
        is None
    )


@pytest.mark.parametrize("order", [("A", "B"), ("B", "A")])
def test_cdk_status_belongs_to_one_rid_and_revision(settings, tmp_path, order):
    service, created = settings
    for name in order:
        service.bundle(
            UpdateSource.CHECK,
            name,
            tmp_path / name,
            {"name": name, "mirrorchyan_rid": name},
        )
        worker = created[-1]
        assert worker.request.cdk == "original"
        status = CdkStatus(
            worker.request.query.revision,
            name,
            CdkState.MISMATCH if name == "A" else CdkState.VALID,
            7004 if name == "A" else 0,
            None if name == "A" else 2000000000,
        )
        complete(worker, UpdateOutcome.CURRENT, cdk_status=status)
    assert service.state.cdk("A").state == CdkState.MISMATCH
    assert service.state.cdk("B").state == CdkState.VALID
    assert cfg.get(cfg.cdk_expired_time) == 2000000000
    cfg.set(cfg.Mcdk, "another")
    assert cfg.get(cfg.cdk_expired_time) == -1
    assert service.state.cdk("A") is service.state.cdk("B") is None


def test_mixed_batch_uses_frozen_settings_and_ignores_display_cache(settings, tmp_path):
    service, created = settings
    items = entries(tmp_path)
    items[0][2]["mirrorchyan_rid"] = "A"
    items[1][2]["github"] = "https://github.com/test/demo"
    for entry in items:
        service.bundle(UpdateSource.CHECK, *entry)
        complete(created[-1], UpdateOutcome.CURRENT, version="v1")
    service.bundles(UpdateSource.MANUAL, items)
    assert len(service.active) == 2
    assert created[-1].request.cdk == "original"
    cfg.set(cfg.force_github, True, save=False)
    complete(created[-1], UpdateOutcome.FAILED)
    assert created[-1].target.name == "B"
    assert not created[-1].request.query.force_github
    assert not created[-1].request.cdk
    complete(created[-1], UpdateOutcome.CURRENT)
    service.bundles(UpdateSource.MANUAL, items)
    assert created[-1].request.query.force_github
    assert not created[-1].request.cdk


def test_application_and_project_notes_are_separate_and_read_legacy(settings):
    service, created = settings
    cfg.set(cfg.multi_resource_adaptation, True, save=False)
    target = service.application(UpdateSource.CHECK)
    assert target.kind == UpdateKind.APPLICATION and target.project == "MFW-PyQt6"
    old = release_note_path("MFW_CFA", "v0")
    old.parent.mkdir(parents=True)
    old.write_text("legacy")
    assert latest_release_note("MFW-PyQt6") == ("v0", "legacy")
    complete(
        created[-1], UpdateOutcome.CURRENT, version=target.version, release_note="fresh"
    )
    assert load_release_notes("MFW-PyQt6") == {target.version: "fresh", "v0": "legacy"}
    assert latest_release_note("MFW-PyQt6") == (target.version, "fresh")
    service.application(UpdateSource.CHECK)
    complete(
        created[-1],
        UpdateOutcome.CURRENT,
        version=target.version,
        release_note="different",
    )
    assert release_note_path(target.project, target.version).read_text() == "fresh"
    cfg.set(cfg.multi_resource_adaptation, False, save=False)
    target = service.application(UpdateSource.CHECK)
    complete(
        created[-1],
        UpdateOutcome.CURRENT,
        version=target.version,
        release_note="project",
    )
    assert load_release_notes(target.project) == {"v1": "project"}
