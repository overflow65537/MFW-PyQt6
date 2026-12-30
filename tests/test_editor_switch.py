"""A failed switch cannot publish a partially initialized editor or lose the old index."""

from unittest.mock import patch

import pytest
from core_case import write_case
from PySide6.QtWidgets import QApplication

from app.core.item import ConfigItem
from app.desktop.config_service import ConfigService
from app.desktop.signals import EditorSignals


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
