"""Configuration publication, template compatibility and editor rollback."""

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from core_case import fake_native, write_case
from PySide6.QtWidgets import QApplication

from app.core.config.repository import JsonConfigRepository
from app.core.item import ConfigItem
from app.core.plan import resolve_device
from app.desktop.config_service import ConfigService, initialize_index
from app.desktop.coordinator import ServiceCoordinator, open_editor_services
from app.desktop.signals import EditorSignals
from app.desktop.system_scheduler import NoopSystemSchedulerBackend


@pytest.fixture
def workspace(tmp_path):
    repo = JsonConfigRepository.at(tmp_path)
    repo.interface = {
        "name": "demo",
        "controller": [{"name": "Phone", "type": "Adb"}, {"name": "PC", "type": "Win32"}],
        "resource": [
            {"name": "Desktop", "controller": "PC"},
            {"name": "Mobile", "controller": ["Phone"]},
        ],
        "task": [{"name": "Daily", "entry": "Start"}],
        "preset": [
            None, {}, {"name": "  "}, {"name": " DEFAULT "},
            {"name": "pc", "controller": ["PC"]},
            {"name": "empty", "label": "Daily", "task": [], "controller": ["Phone"]},
            {"name": "repeat", "label": "Daily", "task": [
                {"name": "Daily", "enabled": False}, {"name": "Daily"},
            ]},
        ],
    }
    return repo


def test_first_launch_writes_complete_children_and_publishes_only_the_first(workspace, tmp_path):
    repo = workspace
    bus = EditorSignals()
    changes = []
    bus.config_changed.connect(changes.append)
    with patch.object(repo, "_save_json", wraps=repo._save_json) as write:
        configs, tasks = open_editor_services(repo, bus)
        first, second = repo.list_configs()
        assert [call.args[0] for call in write.call_args_list] == [
            repo.config_path(first), repo.config_path(second), repo.main_config_path
        ]
        assert changes == [first]
        assert configs.current_config_id == first
        assert [row["name"] for row in configs.list_configs()] == ["Daily", "Daily (2)"]
        empty, repeat = repo.get(first), repo.get(second)
        assert empty.interface_task_list_materialized and not empty.know_task
        assert len(empty.tasks) == 4
        assert resolve_device(empty, repo.interface, tmp_path).resource["name"] == "Mobile"
        assert resolve_device(repeat, repo.interface, tmp_path).resource["name"] == "Mobile"
        assert repeat.know_task == ["Daily", "Daily"]
        assert [task.is_checked for task in repeat.tasks[3:-1]] == [False, True]
        assert len({task.item_id for task in repeat.tasks}) == 6
        assert tasks.current_tasks == empty.tasks
        assert open_editor_services(repo, bus)[0].current_config_id == first
        assert write.call_count == 3


@pytest.mark.parametrize("presets", [None, [], [{"name": "default"}, {"name": "x", "controller": ["PC"]}]])
def test_no_usable_presets_builds_a_single_default(workspace, presets, tmp_path):
    workspace.interface["preset"] = presets
    configs, _ = open_editor_services(workspace, EditorSignals())
    assert len(configs.list_configs()) == 1
    current = configs.get_current_config()
    assert current.name == "Default Config"
    assert current.know_task == ["Daily"]
    assert resolve_device(current, workspace.interface, tmp_path).resource["name"] == "Mobile"


def test_first_controller_without_a_resource_does_not_hide_a_usable_pair(workspace, tmp_path):
    workspace.interface["resource"] = [{"name": "Desktop", "controller": ["PC"]}]
    configs, _ = open_editor_services(workspace, EditorSignals())
    device = resolve_device(configs.get_current_config(), workspace.interface, tmp_path)
    assert (device.controller["name"], device.resource["name"]) == ("PC", "Desktop")
    assert [entry["name"] for entry in configs.list_configs()] == ["pc", "Daily"]


def test_no_compatible_pair_does_not_publish_an_invalid_configuration(workspace):
    workspace.interface["resource"] = [{"name": "Tablet", "controller": ["Other"]}]
    with patch.object(workspace, "save_config") as save, pytest.raises(ValueError):
        open_editor_services(workspace, EditorSignals())
    save.assert_not_called()
    assert not workspace.main_config_path.exists()


def test_missing_current_id_reuses_the_existing_child_and_its_bundle(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    app = QApplication.instance() or QApplication([])
    repo = write_case(tmp_path, "A")
    write_case(tmp_path, "B")
    index = repo.load_main_config()
    index.update(curr_config_id="", config_list=["B", "A"])
    repo.save_main_config(index)
    old = repo.config_path("A").read_bytes()
    with (
        patch("app.desktop.schedule_service.get_system_scheduler_backend", NoopSystemSchedulerBackend),
        patch("app.core.core.MaaFW", side_effect=lambda *a, **k: fake_native()),
    ):
        c = ServiceCoordinator(repo.main_config_path)
        try:
            assert c.runtime.config_id == c.configs.current_config_id == "B"
            assert c.tasks.interface["name"] == "project B"
            assert repo.list_configs() == ["B", "A"]
            assert repo.config_path("A").read_bytes() == old
        finally:
            asyncio.run(c.close())
            app.processEvents()


def test_invalid_second_preset_does_not_write_partial_results(workspace):
    workspace.interface["preset"][-1]["task"] = "invalid"
    with patch.object(workspace, "save_config") as save, pytest.raises(ValueError):
        open_editor_services(workspace, EditorSignals())
    save.assert_not_called()
    assert not workspace.main_config_path.exists()


def test_second_write_failure_cleans_only_this_batch(workspace):
    repo = workspace
    repo.save_config("other", {"name": "existing"})
    save = repo.save_config

    def fail_second(key, data, **kwargs):
        return False if data["name"] == "Daily (2)" else save(key, data, **kwargs)

    with patch.object(repo, "save_config", side_effect=fail_second), pytest.raises(OSError):
        open_editor_services(repo, EditorSignals())
    assert not repo.main_config_path.exists()
    assert list(repo.configs_dir.glob("*.json")) == [repo.config_path("other")]


@pytest.mark.parametrize("collision", ["adopted", "replaced", "unreadable", "cleanup"])
def test_failed_publication_preserves_foreign_or_unverifiable_files(workspace, collision, monkeypatch):
    repo = workspace
    initialize_index(repo)
    save = repo.save_main_config
    key = None
    bus = EditorSignals()
    errors = []
    bus.editor_error.connect(errors.append)

    def conflict(candidate, **kwargs):
        nonlocal key
        key = candidate["config_list"][0]
        if collision == "adopted":
            save({**candidate, "config_list": [key]})
        elif collision == "replaced":
            repo.save_config(key, {"name": "foreign"})
        elif collision == "unreadable":
            repo.main_config_path.write_text("{", encoding="utf-8")
        else:
            def busy(path):
                raise OSError(path)
            monkeypatch.setattr(Path, "unlink", busy)
        return False

    with patch.object(repo, "save_main_config", side_effect=conflict), pytest.raises(OSError):
        open_editor_services(repo, bus)
    assert repo.config_path(key).exists()
    if collision == "adopted":
        assert repo.list_configs() == [key]
        assert list(repo.configs_dir.glob("*.json")) == [repo.config_path(key)]
    else:
        assert errors and str(repo.config_path(key)) in errors[0]


def _change_interface(path, **changes):
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(changes)
    path.write_text(json.dumps(data), encoding="utf-8")
    return data


def _select_pc(coordinator):
    config = coordinator.configs.get_current_config()
    config.tasks[1].task_option = {"controller_type": {"value": "PC"}, "PC": {"hwnd": 42}}
    assert coordinator._config_service.update_config(config.item_id, config)


def test_template_detects_controller_changes_with_identical_choices(editor, tmp_path):
    c, repo, _ = editor
    _change_interface(
        tmp_path / "bundle A/interface.json",
        controller=[{"name": "Offline"}, {"name": "PC"}],
        preset=[{"name": "both", "controller": ["Offline", "PC"]}],
    )
    target = c.configs.target
    before = c.configs.template("A")
    _select_pc(c)
    after = c.configs.template("A")
    assert before.presets == after.presets == (("both", "both"),)
    assert after.controller == "PC" and before.controller == "Offline"
    assert not c.create_config(target, before, "stale", "both", None)
    assert repo.list_configs() == ["A", "B"]


@pytest.mark.parametrize("bundle,expected", [("A", "PC"), ("B", "Phone")])
@pytest.mark.parametrize("source", ["restricted", "free", "default", "share"])
def test_new_configs_use_compatible_clean_device_settings(
    editor, workspace, tmp_path, bundle, expected, source,
):
    c, repo, _ = editor
    _select_pc(c)
    spec = workspace.interface
    spec["preset"] = [
        {"name": "pc", "controller": ["PC"]},
        {"name": "phone", "controller": "Phone"},
        {"name": "default"},
        {"name": "free", "task": []},
    ]
    _change_interface(tmp_path / f"bundle {bundle}/interface.json", **spec)
    template = c.configs.template(bundle)
    assert template.controller == expected
    assert [key for key, _ in template.presets] == [expected.lower(), "default", "free"]
    added = []
    c.view_signals.config_added.connect(added.append)
    with patch.object(c._config_repo, "save_main_config", wraps=c._config_repo.save_main_config) as save:
        preset = {"restricted": expected.lower(), "free": "free"}.get(source)
        shared = [{"name": "Daily"}] if source == "share" else None
        key = c.create_config(c.tasks.target, template, "new", preset, shared)
        save.assert_called_once()
    assert key and c.runtime.config_id == key
    saved = repo.get(key)
    assert saved.tasks[1].task_option == {"controller_type": expected}
    device = resolve_device(saved, spec, tmp_path)
    assert device.controller["name"] == expected
    assert device.resource["name"] == ("Desktop" if expected == "PC" else "Mobile")
    assert [item.item_id for item in added] == [key]


def test_failed_new_editor_does_not_publish_a_row_or_leave_a_child(editor):
    c, repo, signals = editor
    added = []
    c.view_signals.config_added.connect(added.append)
    target = c.tasks.target
    errors = []
    c._core_signals.editor_error.connect(errors.append)
    with patch.object(c, "_activate_runtime_context", side_effect=RuntimeError):
        assert not c.add_config(ConfigItem("new", "new", [], [], "B"))
    QApplication.processEvents()
    assert not added and not signals and len(errors) == 1
    assert c.tasks.target == target and c.runtime.config_id == "A"
    assert repo.list_configs() == ["A", "B"] and not repo.config_path("new").exists()


def test_failed_in_memory_rollback_disables_writes_even_if_index_was_restored(editor):
    c, repo, signals = editor
    with patch.object(c.options, "_bind", side_effect=RuntimeError):
        assert not c.select_config("B")
    QApplication.processEvents()
    assert not signals and repo.load_main_config()["curr_config_id"] == "A"
    assert c.runtime.snapshot().editing_blocked and not c.select_config("B")
    assert not c.tasks.set_checked(c.tasks.target, ["T"], False)


def test_refresh_and_rapid_round_trip_reject_queued_stale_signals(editor):
    c, repo, signals = editor
    options = []
    c.view_signals.options_loaded.connect(lambda: options.append(True))
    c._core_signals.options_loaded.emit()
    previous = c.tasks.target
    assert c.select_config("B") and c.select_config("A")
    assert c.tasks.target.revision == previous.revision + 2
    with patch.object(c._config_repo, "save_main_config") as save:
        c._refresh_current_editor()
        assert c.select_config("A")
        save.assert_not_called()
    QApplication.processEvents()
    assert c.tasks.target.revision == previous.revision + 3
    assert not c.tasks.set_checked(previous, ["T"], False)
    assert repo.load_main_config()["curr_config_id"] == "A"
    assert signals == ["A"] and not options


def test_no_selection_never_resets_an_unreadable_existing_child(workspace):
    repo = workspace
    repo.save_config("bad", {"tasks": [None]})
    index = {"curr_config_id": "", "config_list": ["bad"], "bundle": {}}
    repo.save_main_config(index)
    with pytest.raises(OSError):
        open_editor_services(repo, EditorSignals())
    assert repo.load_main_config() == index
    repo.save_config("good", {"name": "usable"})
    repo.save_main_config({**index, "config_list": ["bad", "good"]})
    assert open_editor_services(repo, EditorSignals())[0].current_config_id == "good"
    assert repo.load_config("bad") == {"tasks": [None]}


def test_index_rollback_conflict_keeps_an_externally_adopted_configuration(editor):
    c, repo, signals = editor
    old = c.tasks.target

    def conflict(key):
        current = repo.load_main_config()
        assert current["curr_config_id"] == key
        current["foreign"] = True
        assert repo.save_main_config(current)
        raise RuntimeError("binding failed")

    with patch.object(c, "_activate_runtime_context", side_effect=conflict):
        assert not c.add_config(ConfigItem("new", "new", [], [], "A"))
    QApplication.processEvents()
    assert repo.load_main_config()["foreign"] and repo.get("new").name == "new"
    assert c.tasks.target == old and c.runtime.config_id == "A"
    assert c.runtime.snapshot().editing_blocked and not signals


def test_failed_and_successful_refresh_preserve_drafts_on_existing_facades(editor):
    c, _, signals = editor
    tasks, options = c.tasks, c.options
    initial = tasks.target
    assert options.select_task(initial, "Controller")
    assert not options.update_controller_options(options.binding, "agent_timeout", "invalid")
    assert options.has_drafts
    with (
        patch.object(c, "_activate_runtime_context", side_effect=RuntimeError),
        pytest.raises(OSError),
    ):
        c._refresh_current_editor()
    QApplication.processEvents()
    assert tasks.target == initial and not signals
    assert options.form_values(options.binding, "agent", {})["agent_timeout"] == "invalid"
    c._refresh_current_editor()
    assert c.tasks is tasks and c.options is options
    assert options.select_task(tasks.target, "Controller")
    assert options.form_values(options.binding, "agent", {})["agent_timeout"] == "invalid"


def test_retry_same_candidate_after_busy_or_failed_write(editor):
    c, repo, _ = editor
    item = ConfigItem("new", "new", [], [], "A")
    with repo.execution("new"):
        assert not c.add_config(item)
    with patch.object(c._config_repo, "save_main_config", return_value=False):
        assert not c.add_config(item)
    assert not repo.config_path("new").exists()
    assert c.add_config(item) == c.runtime.config_id == "new"


def test_loading_configuration_service_does_not_create_an_editor_or_index(workspace):
    configs = ConfigService(workspace, EditorSignals())
    assert not configs.current_config_id and not configs.list_configs()
    assert not workspace.main_config_path.exists()
