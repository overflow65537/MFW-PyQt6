"""A failed switch cannot publish a partially initialized editor or lose the old index."""

from threading import Event, get_ident
from unittest.mock import patch

import pytest
from core_case import write_case
from PySide6.QtCore import QEvent, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from app.core.config.interface import InterfaceDocument
from app.core.item import ConfigItem
from app.desktop.config_service import ConfigService
from app.desktop.signals import EditorSignals
from app.view.task_interface.components.list_widget import ConfigListWidget


def _wait_switch(picker):
    loop = QEventLoop()
    picker.switching.connect(loop.quit)
    QTimer.singleShot(3000, loop, loop.quit)
    loop.exec()
    QApplication.processEvents()
    assert picker._switch is None


def test_slow_switch_can_be_superseded_before_any_migration(editor, monkeypatch):
    c, repo, signals = editor
    picker = ConfigListWidget(c)
    original = repo.config_path("B").read_bytes()
    started, release = Event(), Event()
    prepare = InterfaceDocument._translate_interface
    workers = []

    def slow(doc):
        workers.append(get_ident())
        if len(workers) == 1:
            started.set()
            release.wait(3)
        prepare(doc)

    monkeypatch.setattr(InterfaceDocument, "_translate_interface", slow)
    try:
        picker.set_current_config("B")
        assert started.wait(2) and workers[0] != get_ident()
        stale = picker._switch
        assert stale is not None and c.configs.current_config_id == "A"
        picker.set_current_config("A")
        assert picker._switch is None
        loop = QEventLoop()
        stale.ready.connect(loop.quit)
        QTimer.singleShot(3000, loop, loop.quit)
        release.set()
        loop.exec()
        QApplication.processEvents()
        assert stale.editor is not None
        assert not signals and c.runtime.config_id == "A"
        assert repo.config_path("B").read_bytes() == original
        picker.set_current_config("B")
        _wait_switch(picker)
        assert signals == ["B"] and c.runtime.config_id == "B"
        assert repo.load_main_config()["curr_config_id"] == "B"
    finally:
        release.set()
        picker.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("failure", ["load", "save", "activate"])
def test_picker_restores_selection_when_async_switch_fails(editor, failure):
    c, repo, signals = editor
    picker = ConfigListWidget(c)
    fail = {
        "load": patch(
            "app.desktop.coordinator.InterfaceDocument", side_effect=ValueError
        ),
        "save": patch.object(c._config_repo, "save_main_config", return_value=False),
        "activate": patch.object(
            c, "_activate_runtime_context", side_effect=RuntimeError
        ),
    }
    try:
        with fail[failure]:
            picker.set_current_config("B")
            _wait_switch(picker)
        assert not signals and c.runtime.config_id == "A"
        assert repo.load_main_config()["curr_config_id"] == "A"
        assert picker.itemWidget(picker.currentItem()).item.item_id == "A"
        assert c.options.current_task_id == "T"
    finally:
        picker.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_prepared_switch_rechecks_concurrent_config_write_before_publish(editor):
    c, repo, _ = editor
    loop = QEventLoop()
    request = c.request_config_switch("B", loop.quit)
    QTimer.singleShot(3000, loop, loop.quit)
    loop.exec()
    assert request.editor is not None
    updated = repo.load_config("B")
    updated["tasks"][-1]["is_checked"] = False
    assert repo.save_config("B", updated)
    assert c.commit_config_switch(request)
    assert not c.tasks.get_task("T").is_checked
    assert not c.commit_config_switch(request)


@pytest.mark.parametrize(
    "failure", ["interface", "tasks", "options", "index", "activate"]
)
def test_switch_failure_keeps_previous_editor(editor, failure, tmp_path):
    c, repo, signals = editor
    old = c.runtime.monitor
    if failure == "interface":
        (tmp_path / "bundle B/interface.json").write_text("{broken")
        attempt = c.select_config("B")
    else:
        inject = {
            "tasks": patch.object(c._config_repo, "save_config", return_value=False),
            "options": patch(
                "app.desktop.coordinator.OptionService", side_effect=ValueError
            ),
            "index": patch.object(
                c._config_repo, "save_main_config", return_value=False
            ),
            "activate": patch.object(
                c, "_activate_runtime_context", side_effect=RuntimeError
            ),
        }
        with inject[failure]:
            attempt = c.select_config("B")
    assert not attempt
    QApplication.processEvents()
    assert signals == []
    assert repo.load_main_config()["curr_config_id"] == "A"
    assert c.configs.current_config_id == c.runtime.config_id == "A"
    assert c.options.current_task_id == "T" and c.runtime.monitor is old
    assert c.interface_api.data["name"] == c.tasks.interface["name"] == "project A"
    assert c.tasks.set_checked(c.tasks.target, ["T"], False)
    assert not next(t for t in repo.get("A").tasks if t.item_id == "T").is_checked


def test_switch_does_not_publish_candidate_while_saving(editor):
    c, repo, signals = editor
    seen = []

    def refuse(candidate, **_):
        seen.append(
            (
                c.configs.current_config_id,
                c.runtime.config_id,
                candidate["curr_config_id"],
            )
        )
        return False

    with patch.object(c._config_repo, "save_main_config", side_effect=refuse):
        assert not c.select_config("B")
    assert seen == [("A", "A", "B")]
    assert repo.load_main_config()["curr_config_id"] == "A"
    assert not signals


@pytest.mark.parametrize("change", ["removed", "moved"])
def test_switch_rejects_index_changed_after_preparing_the_target(editor, change):
    c, repo, signals = editor
    save = c._config_repo.save_main_config
    concurrent = repo.load_main_config()
    if change == "removed":
        # A leftover file is possible if another application couldn't unlink it.
        concurrent["config_list"].remove("B")
    else:
        concurrent["bundle"]["B"]["path"] = "replaced"

    def commit(candidate, **kw):
        assert repo.save_main_config(concurrent)
        return save(candidate, **kw)

    with patch.object(c._config_repo, "save_main_config", side_effect=commit):
        assert not c.select_config("B")
    QApplication.processEvents()
    assert not signals
    assert repo.load_main_config() == concurrent
    assert c.configs.current_config_id == c.runtime.config_id == "A"
    assert c.interface_api.data["name"] == "project A"
    assert c.options.current_task_id == "T"


def test_success_rebinds_existing_facades_exactly_once(editor):
    c, repo, signals = editor
    tasks, options, interface = c.tasks, c.options, c.interface_api
    assert c.select_config("B") and c.select_config("B")
    QApplication.processEvents()
    assert signals == ["B"]
    assert c.runtime.config_id == repo.load_main_config()["curr_config_id"] == "B"
    assert tasks.interface["name"] == interface.data["name"] == "project B"
    assert options.current_task_id is None


def test_failed_rollback_blocks_edits(editor):
    c, _, signals = editor
    save = c._config_repo.save_main_config

    def attempt(data, **kw):
        if data["curr_config_id"] == "A":
            return False
        return save(data, **kw)

    with (
        patch.object(c._config_repo, "save_main_config", side_effect=attempt),
        patch.object(c, "_activate_runtime_context", side_effect=RuntimeError),
    ):
        assert not c.select_config("B")
    QApplication.processEvents()
    assert not signals
    assert c.runtime.snapshot().editing_blocked
    assert not c.tasks.set_checked(c.tasks.target, ["T"], False)
    assert not c.select_config("B")


def test_delete_prepares_replacement_and_checks_index_before_file_cleanup(
    editor, tmp_path
):
    c, repo, signals = editor
    with patch.object(c._config_repo, "save_main_config", return_value=False):
        assert not c.delete_config("A")
    assert c.configs.current_config_id == "A"
    assert repo.config_path("A").exists() and not signals
    bad = tmp_path / "bundle B/interface.json"
    content = bad.read_bytes()
    bad.write_text("{}")
    assert not c.delete_config("A")
    assert repo.config_path("A").exists()
    bad.write_bytes(content)
    with patch.object(c._config_repo, "delete_config", side_effect=OSError("busy")):
        assert c.delete_config("A")
    assert c.configs.current_config_id == c.runtime.config_id == "B"
    assert repo.list_configs() == ["B"] and repo.config_path("A").exists()


@pytest.mark.parametrize("file_fails", [True, False])
def test_new_config_does_not_leak_on_save_failure(tmp_path, file_fails):
    repo = write_case(tmp_path, "B")
    service = ConfigService(repo, EditorSignals())
    with patch.object(
        repo, "save_config" if file_fails else "save_main_config", return_value=False
    ):
        assert not service.create_config(ConfigItem("New", "new", [], [], "B"))
    assert not repo.config_path("new").exists()
    assert repo.list_configs() == ["B"]
    assert not service.get_config("new")
