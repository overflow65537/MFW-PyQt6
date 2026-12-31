"""Startup update sequencing and directory-scoped editor refresh, offline."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest
from PySide6.QtWidgets import QApplication
from update_case import Worker, complete

from app.desktop.app_command_dispatcher import AppCommandDispatcher
from app.desktop.contracts import UpdateOutcome, UpdateSource
from app.desktop.startup import StartupFlow, StartupIntent
from app.ipc.protocol import IpcCommand, IpcRequest
from app.utils.local_update import stage_local_update_package


@pytest.fixture
def session(editor, monkeypatch):
    c, _, _ = editor
    workers = []

    def worker(*args, **kwargs):
        item = Worker(*args, **kwargs)
        workers.append(item)
        return item

    monkeypatch.setattr("app.desktop.updates.Update", worker)
    monkeypatch.setattr("app.desktop.updates.MultiResourceUpdate", worker)
    dispatcher = SimpleNamespace(shutting_down=False, submit_startup=Mock())
    dispatcher.submit_startup.return_value.succeeded = True
    flow = StartupFlow(c, dispatcher)
    prompts, messages, summaries = [], [], []
    flow.prompt_requested.connect(prompts.append)
    flow.notice.connect(lambda *v: messages.append(v))
    c.updates.batch_finished.connect(summaries.append)
    install = Mock()
    monkeypatch.setattr("app.desktop.startup.install_pending", install)
    result = SimpleNamespace(
        c=c,
        flow=flow,
        dispatcher=dispatcher,
        submit=dispatcher.submit_startup,
        workers=workers,
        prompts=prompts,
        messages=messages,
        batches=summaries,
        install=install,
    )
    yield result
    flow.close()
    c.updates.begin_shutdown()
    for current in workers:
        if c.updates.active and current.target == c.updates.active[0]:
            complete(current, UpdateOutcome.CANCELLED)


def intent(*, updates=True, bundles=False, run=True, key="A"):
    return StartupIntent(key, run, run, updates, bundles, bundles)


def prepare_installer():
    archive = Path("download.zip")
    with ZipFile(archive, "w") as payload:
        payload.writestr("application", "offline")
    return stage_local_update_package(archive)


@pytest.mark.parametrize(
    "result",
    [
        UpdateOutcome.CURRENT,
        UpdateOutcome.FAILED,
        UpdateOutcome.CANCELLED,
        UpdateOutcome.APPLIED,
    ],
)
def test_application_then_resource_batch_only_one_run_with_frozen_target(
    session, result
):
    s = session
    s.flow.start(intent(bundles=True))
    assert s.workers[0].target.source == UpdateSource.STARTUP
    assert s.c.select_config("B")
    complete(s.workers[0], result)
    s.submit.assert_not_called()
    first = s.batches[0]
    s.c.updates.batch_finished.emit(first)
    assert len(s.workers) == 2
    assert s.workers[1].target.name == "A"
    complete(s.workers[1], UpdateOutcome.CURRENT)
    s.submit.assert_not_called()
    assert s.workers[2].target.name == "B"
    complete(s.workers[2], UpdateOutcome.CURRENT)
    for batch in s.batches[:]:
        s.c.updates.batch_finished.emit(batch)
    s.c.updates.application(UpdateSource.MANUAL)
    complete(s.workers[3], UpdateOutcome.CURRENT)
    s.flow.start(intent())
    s.submit.assert_called_once()
    request = s.submit.call_args.args[0]
    assert request.command == IpcCommand.RUN and request.params == {
        "config_id": "A",
        "force_restart": False,
    }
    assert s.c.configs.current_config_id == "B"


@pytest.mark.parametrize("shared", [True, False])
def test_reload_follows_real_directory_not_name_or_selected_id(
    session, shared, tmp_path
):
    s = session
    path = tmp_path / "bundle A"
    if shared:
        assert s.c._config_service.update_bundle("B", str(path / "."))
    s.c.updates.bundle(UpdateSource.MANUAL, "A", path, s.c.tasks.interface)
    assert s.c.select_config("B")
    assert s.c.options.select_task(s.c.tasks.target, "T")
    target = s.c.tasks.target
    selected = s.c.options.binding
    original = json.loads((path / "interface.json").read_text())
    (path / "interface.json").write_text(json.dumps({**original, "version": "v2.0.0"}))
    directories = []
    s.c.view_signals.bundle_refreshed.connect(directories.append)
    complete(s.workers[0], UpdateOutcome.APPLIED)
    assert directories == [str(path)]
    assert s.c.configs.current_config_id == "B"
    if shared:
        assert s.c.tasks.interface["version"] == "v2.0.0"
        assert target != s.c.tasks.target
    else:
        assert s.c.tasks.interface["version"] == "v1.0.0"
        assert target == s.c.tasks.target
        assert selected == s.c.options.binding


def test_unreadable_updated_resource_blocks_affected_start_only(session, tmp_path):
    s = session
    s.flow.start(intent())
    target = s.c.tasks.target
    directory = tmp_path / "bundle A"
    (directory / "interface.json").write_text("{not valid")
    complete(s.workers[0], UpdateOutcome.APPLIED)
    assert s.flow.outcome == "resource_unavailable"
    assert s.c.tasks.target == target
    assert directory in s.c.updates.unavailable
    (result,) = s.batches[0].results
    assert result.outcome == UpdateOutcome.FAILED and str(directory) in result.message
    s.submit.assert_not_called()


def test_other_broken_bundle_does_not_prevent_automatic_run(session, tmp_path):
    s = session
    s.flow.start(intent(bundles=True))
    complete(s.workers[0], UpdateOutcome.CURRENT)
    complete(s.workers[1], UpdateOutcome.CURRENT)
    (tmp_path / "bundle B/interface.json").unlink()
    complete(s.workers[2], UpdateOutcome.APPLIED)
    assert tmp_path / "bundle B" in s.c.updates.unavailable
    s.submit.assert_called_once()


@pytest.mark.parametrize("existing", [True, False])
@pytest.mark.parametrize("accept", [True, False])
def test_restart_pending_or_downloaded_blocks_run_until_choice(
    session, accept, existing
):
    s = session
    if existing:
        prepare_installer()
    s.flow.start(intent())
    if not existing:
        prepare_installer()
        complete(s.workers[0], UpdateOutcome.RESTART)
    (prompt,) = s.prompts
    s.flow.answer("old", False)
    s.submit.assert_not_called()
    s.flow.answer(prompt.key, accept)
    s.flow.answer(prompt.key, not accept)
    if accept:
        s.install.assert_called_once_with(direct=True)
        s.submit.assert_not_called()
        assert s.flow.closed
    else:
        s.submit.assert_called_once()
        s.install.assert_not_called()


def test_failed_install_can_retry_but_does_not_submit_again(session):
    s = session
    prepare_installer()
    s.install.side_effect = [PermissionError("locked"), None]
    s.flow.start(intent())
    s.flow.answer(s.prompts[0].key, True)
    assert "locked" in s.messages[-1][1]
    assert not s.flow.closed
    s.c.updates.install_requested.emit()
    assert not s.prompts[1].auto_accept
    s.flow.answer(s.prompts[1].key, True)
    assert s.install.call_count == 2
    s.submit.assert_called_once()


def test_shutdown_and_invalid_target_never_fall_back(session):
    s = session
    s.flow.start(intent(key="missing"))
    assert not s.workers and s.messages
    s.submit.assert_not_called()
    flow = StartupFlow(s.c, s.dispatcher)
    flow.start(intent())
    flow.close()
    complete(s.workers[0], UpdateOutcome.CURRENT)
    s.submit.assert_not_called()


def test_disabled_auto_update_checks_without_autorun(session):
    s = session
    s.flow.start(intent(updates=False, run=False))
    assert s.flow.outcome == "disabled"
    assert s.workers[0].target.source == UpdateSource.CHECK
    complete(s.workers[0], UpdateOutcome.AVAILABLE)
    s.submit.assert_not_called()


def test_skip_empty_resource_batch_and_ci_policy(session, monkeypatch):
    from app.common.config import cfg

    s = session
    monkeypatch.setattr(cfg, "get", lambda *_: True)
    restricted = SimpleNamespace(
        tasks=SimpleNamespace(interface={"version": "v2-ALPHA"}), configs=s.c.configs
    )
    policy = StartupIntent.read(restricted, True, None)
    assert not policy.application and not policy.bundles and policy.auto_run
    monkeypatch.setattr(
        s.c.bundles, "entries", lambda: [("CI", ".", {"version": "ci-123"})]
    )
    s.flow.start(intent(bundles=True))
    complete(s.workers[0], UpdateOutcome.CURRENT)
    QApplication.processEvents()
    assert s.batches[-1].skipped == ("CI",)
    s.submit.assert_called_once()


def test_dispatcher_finishes_startup_switch_before_run(session, monkeypatch):
    from unittest.mock import AsyncMock

    from app.common.config import cfg

    s = session
    monkeypatch.setattr(s.c, "run_configuration", AsyncMock(return_value=True))
    get = cfg.get

    def read(key):
        if key in (cfg.auto_update, cfg.bundle_auto_update):
            return False
        return get(key)

    monkeypatch.setattr(cfg, "get", read)

    async def main():
        loop = asyncio.get_running_loop()
        dispatcher = AppCommandDispatcher(loop)
        dispatcher.submit_startup(
            IpcRequest(IpcCommand.SWITCH_CONFIG, {"config_id": "B"})
        )
        dispatcher.attach_window(SimpleNamespace(service_coordinator=s.c))
        flow = StartupFlow(s.c, dispatcher)
        flow.schedule(loop, direct=True, config_id="B")
        await asyncio.sleep(0)
        await dispatcher.wait_idle()
        await asyncio.sleep(0)
        await dispatcher.wait_idle()
        assert flow.outcome == "submitted"
        s.c.run_configuration.assert_awaited_once_with("B")
        await dispatcher.close()

    asyncio.run(main())


def test_failure_creating_worker_continues_only_the_reserved_batch(
    session, monkeypatch
):
    s = session
    monkeypatch.setattr(
        "app.desktop.updates.Update", Mock(side_effect=OSError("not available"))
    )
    s.flow.start(intent())
    assert s.batches[0].results[0].outcome == UpdateOutcome.FAILED
    assert not s.flow.waiting_for
    s.submit.assert_called_once()


def test_restart_dialog_cancel_stops_timer_and_retains_the_retry(session):
    from PySide6.QtWidgets import QDialog, QWidget

    from app.view.main_window.restart import RestartDialog

    s = session
    prepare_installer()
    window = QWidget()
    presenter = RestartDialog(window, s.flow)
    s.flow.start(intent())
    assert presenter.timer.isActive()
    assert s.flow.prompt.auto_accept
    presenter.dialog.finished.emit(QDialog.DialogCode.Rejected)
    assert not presenter.timer.isActive()
    assert presenter.dialog is None
    s.submit.assert_called_once()
    s.c.updates.install_requested.emit()
    assert presenter.dialog
    assert not presenter.timer.isActive()
    s.flow.close()
    presenter.close()
    assert presenter.dialog is None
    s.install.assert_not_called()
    window.deleteLater()
