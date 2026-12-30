"""A failed switch cannot publish a partially initialized editor or lose the old index."""

import asyncio
from unittest.mock import Mock, patch

import pytest
from core_case import fake_native, write_case
from PySide6.QtWidgets import QApplication

from app.core.item import ConfigItem
from app.desktop.config_service import ConfigService
from app.desktop.coordinator import ServiceCoordinator
from app.desktop.signals import EditorSignals


@pytest.fixture
def editor(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    app = QApplication.instance() or QApplication([])
    for name in "AB":
        repo = write_case(tmp_path, name)
    index = repo.load_main_config()
    index["curr_config_id"] = "A"
    repo.save_main_config(index)
    with (
        patch("app.core.core.MaaFW", side_effect=lambda *a, **k: fake_native()),
        patch("app.desktop.coordinator.ScheduleService") as schedule,
    ):
        schedule.return_value.schedules_changed = Mock()
        c = ServiceCoordinator(repo.main_config_path)
        assert c.select_task("T")
        app.processEvents()
        signals = []
        c.view_signals.config_changed.connect(signals.append)
        try:
            yield c, repo, signals
        finally:
            asyncio.run(c.close())
            app.processEvents()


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
    assert c.update_task_checked("T", False)
    assert not next(t for t in repo.get("A").tasks if t.item_id == "T").is_checked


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
    assert not c.update_task_checked("T", False)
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
