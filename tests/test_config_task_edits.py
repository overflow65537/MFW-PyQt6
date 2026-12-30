from copy import deepcopy

import pytest

from app.common.constants import _RESOURCE_
from app.desktop.signals import EditorSignals
from app.desktop.config_service import ConfigService, JsonConfigRepository
from app.desktop.option_service import OptionService
from app.desktop.task_service import TaskService


@pytest.fixture
def services(tmp_path):
    interface = {
        "name": "Test",
        "controller": [{"name": "Android", "type": "Adb"}],
        "resource": [{"name": "A", "option": ["level"]}, {"name": "B"}],
        "setting": [{"name": "General", "option": ["common", "regional"]}],
        "task": [{"name": "Daily", "option": ["level"], "entry": "Start"}],
        "option": {
            "common": {"cases": [{"name": "yes"}]},
            "regional": {"resource": ["B"], "cases": [{"name": "on"}]},
            "level": {"cases": [{"name": "1"}, {"name": "2"}]},
        },
    }
    bus = EditorSignals()
    repo = JsonConfigRepository(tmp_path / "main.json", tmp_path / "configs", interface)
    configs = ConfigService(repo, bus)
    tasks = TaskService(configs, bus, interface)
    return configs, tasks, OptionService(tasks, bus)


def test_setting_survives_resource_edits_and_filtered_forms(services):
    configs, tasks, options = services
    options.select_task(_RESOURCE_)
    stale = deepcopy(tasks.get_task(_RESOURCE_))
    assert options.update_resource_selection("B")
    assert options.update_setting_options({"regional": {"value": "on"}})
    assert options.update_resource_selection("A")
    assert "regional" not in options.get_setting_form_structure()
    assert options.update_setting_options({"common": {"value": "yes"}})
    expected = {"regional": {"value": "on"}, "common": {"value": "yes"}}
    assert options.get_options()["setting_options"] == expected
    assert options.update_resource_options({"level": {"value": "2"}}, ["level"])
    assert configs.get_current_setting_options() == expected
    assert tasks.update_tasks([stale])
    assert configs.get_current_setting_options() == expected


def test_opening_a_legacy_config_assigns_task_ids_once(services):
    configs, tasks, _ = services
    key = configs.current_config_id
    raw = configs.repo.load_config(key)
    raw["tasks"][3].pop("item_id")
    raw["tasks"][3]["custom"] = True
    configs.repo.save_config(key, raw)
    configs.get_config(key)
    assert "item_id" not in configs.repo.load_config(key)["tasks"][3]
    tasks.on_config_changed(key)
    assigned = tasks.get_tasks()[3].item_id
    assert assigned == configs.repo.load_config(key)["tasks"][3]["item_id"]
    assert configs.repo.load_config(key)["tasks"][3]["custom"]
    tasks.on_config_changed(key)
    assert assigned == tasks.get_tasks()[3].item_id


def test_edit_after_runner_success_preserves_quota(services):
    from datetime import datetime

    from app.core.run_rule import (
        STATE_KEY, append_success, default_run_rule_config, default_state, evaluate_run_rule,
    )

    configs, tasks, options = services
    task = tasks.get_tasks()[3]
    options.select_task(task.item_id)
    rule = default_run_rule_config()
    rule["enabled"] = True
    assert options.update_speedrun_config(rule)
    now = datetime(2026, 12, 29, 12)
    state = append_success(default_state(), now)
    live = configs.get_current_config()
    live.tasks[3].task_option[STATE_KEY] = state
    configs.update_config(live.item_id, live)
    assert options.get_current_run_rule_state() == state
    assert options.update_option("level", {"value": "2"})
    saved = configs.get_current_config().tasks[3].task_option
    assert saved[STATE_KEY] == state
    assert not evaluate_run_rule(saved["_speedrun_config"], saved[STATE_KEY], now).allow


def test_sharing_preserves_rules_but_not_success_history(services):
    from app.utils.config_share import decode_share_payload, encode_config_tasks

    configs, tasks, _ = services
    config = configs.get_current_config()
    options = config.tasks[3].task_option
    options["_run_rule_state"] = {"successes": ["2026-01-01T12:00:00"]}
    options["_speedrun_state"] = {"run_count": 1}
    payload = decode_share_payload(encode_config_tasks(config, bundle="Test", resource_version="1"))
    exported = payload.tasks[0]["task_option"]
    assert exported["_speedrun_config"] == options["_speedrun_config"]
    assert "_run_rule_state" not in exported and "_speedrun_state" not in exported
    assert "_run_rule_state" in options
    assert tasks.init_config_from_shared([config.tasks[3].to_dict()])
    imported = configs.get_current_config().tasks[3].task_option
    assert imported == exported


def test_switch_short_case_builds_a_canonical_branch_with_input(services):
    _, _, options = services
    definitions = {
        "flag": {"type": "switch", "cases": [{"name": "Y", "option": "count"}, {"name": "N"}]},
        "count": {"type": "input", "inputs": [{"name": "n"}]},
    }
    form = options.process_option_def(definitions["flag"], definitions, "flag")
    assert form["children"]["Yes"]["type"] == "input"
    assert form["children"]["Yes"]["inputs"] == [{"name": "n"}]


def test_controller_connection_edits_preserve_pi_options(services):
    from app.common.constants import _CONTROLLER_
    from app.core.utils.pipeline_helper import get_controller_option_pipeline_override

    configs, tasks, options = services
    tasks.interface["controller"][0]["option"] = ["level"]
    tasks.interface["option"]["level"]["cases"][0]["pipeline_override"] = {"N": {"timeout": 123}}
    options.select_task(_CONTROLLER_)
    assert options.update_controller_options({"controller_options": {"level": {"value": "1"}}})
    assert options.update_controller_options({"gpu": 2})
    controller = configs.get_current_config().tasks[1]
    assert get_controller_option_pipeline_override(tasks.interface, controller.task_option) == {
        "N": {"timeout": 123}
    }


@pytest.mark.parametrize("field", ["gpu", "wait_time", "selection"])
def test_controller_edit_preserves_newer_detected_device(services, tmp_path, field):
    from functools import partial

    from app.common.constants import _CONTROLLER_
    from app.core.plan import resolve_device
    from app.core.runner.inputs import save_device

    configs, tasks, options = services
    assert options.select_task(_CONTROLLER_)
    old = {"adb_path": "adb", "address": "127.0.0.1:10100"}
    assert options.update_controller_options({"Android": old})
    config = configs.get_current_config()
    spec = resolve_device(config, tasks.interface, tmp_path)
    detected = {
        "address": "127.0.0.1:10101",
        "device_name": "android NEW",
        "config": {"extras": {"mumu": {"index": 1}}},
    }
    assert configs.repo.update(
        config.item_id, partial(save_device, bundle=config.bundle, spec=spec, detected=detected)
    )
    if field == "gpu":
        assert options.update_controller_options({"gpu": 2})
    elif field == "wait_time":
        assert options.update_controller_field("Android", "adb", "adb_wait_time", "3")
    else:
        assert options.update_controller_selection("Android", {"display_short_side": 720})
    saved = configs.get_current_config().tasks[1].task_option
    assert saved == tasks.get_task(_CONTROLLER_).task_option == options.get_options()
    assert saved["Android"]["adb_path"] == "adb"
    assert {k: saved["Android"][k] for k in detected} == detected
    if field == "gpu":
        assert saved["gpu"] == 2
    elif field == "wait_time":
        assert saved["Android"]["wait_time"] == 3
    else:
        assert saved["Android"]["display_short_side"] == 720


def test_form_and_task_execution_omit_nested_options_for_other_resources(services):
    _, tasks, options = services
    tasks.interface["option"]["level"]["cases"][0]["option"] = ["regional", "common"]
    task = tasks.get_tasks()[3]
    task.task_option["level"]["branches"] = {"1": {"regional": {"value": "on"}}}
    tasks.interface["option"]["regional"]["cases"][0]["pipeline_override"] = {"N": {"timeout": 1}}
    options.select_task(task.item_id)
    assert options.get_form_structure()["level"]["children"]["1"]["name"] == "common"
    assert tasks.get_task_execution_info(task.item_id)["pipeline_override"] == {}
    assert options.update_options({"level": {"value": "2"}})
    assert tasks.get_task(task.item_id).task_option["level"]["branches"]["1"]["regional"] == {
        "value": "on"
    }


def test_task_visibility_survives_cache_replacement(services):
    from app.presentation.task.task_list import is_visible

    _, tasks, options = services
    tasks.interface["task"][0]["resource"] = ["b"]
    task = tasks.get_tasks()[3]
    target = tasks.config_service.target
    assert not tasks.set_checked(target, [task.item_id], True)
    assert tasks.update_task(deepcopy(task))
    assert tasks.get_task(task.item_id).is_hidden
    assert not is_visible(tasks.get_task(task.item_id), False)
    assert options.update_resource_selection("B")
    order = [t.item_id for t in tasks.get_tasks()]
    assert tasks.reorder_tasks(target, order, order)
    assert is_visible(tasks.get_task(task.item_id), False)


def test_reading_another_bundle_does_not_migrate_with_active_interface(services):
    from app.core.item import ConfigItem

    configs, tasks, _ = services
    old = ConfigItem("Other", "other", [], [], "Bundle B", global_options={"flag": "on"})
    old.interface_task_list_materialized = True
    configs.save_config("other", old)
    raw = configs.repo.load_config("other")
    assert configs.get_config("other").tasks == []
    assert configs.repo.load_config("other") == raw
    assert configs.select("other")
    tasks.reload_interface({
        "name": "Bundle B",
        "controller": [{"name": "PC"}],
        "resource": [{"name": "Other"}],
        "task": [],
    })
    migrated = configs.get_current_config()
    assert migrated.tasks[1].task_option["controller_type"] == "PC"
    assert migrated.tasks[2].task_option == {"resource": "Other", "setting_options": {"flag": "on"}}
    assert not ConfigService.prepare_config(migrated, tasks.interface)


@pytest.mark.parametrize("source,count", [("default", 100), ("preset", 1), ("shared", 2)])
def test_create_config_writes_complete_task_list_once(services, tmp_path, source, count):
    from unittest.mock import Mock, patch

    from app.desktop.coordinator import ServiceCoordinator
    from app.core.item import ConfigItem

    configs, tasks, options = services
    tasks.interface["task"] = [
        {"name": f"Task{i}", "entry": "Start", "option": ["level"]} for i in range(100)
    ]
    tasks.interface["preset"] = [
        {"name": "one", "task": [{"name": "Task42", "option": {"level": "2"}}]}
    ]
    tasks.default_option = tasks.gen_default_option()
    co = ServiceCoordinator.__new__(ServiceCoordinator)
    co._config_service = configs
    co._task_service = tasks
    co._option_service = options
    co._interface_path = tmp_path / "interface.json"
    co._resolve_interface_path_from_bundle = Mock(return_value=co._interface_path)
    co._view_signals = Mock()
    configs.signal_bus.config_changed.connect(tasks.on_config_changed)
    events = []
    tasks.signal_bus.config_changed.connect(events.append)
    item = ConfigItem("New", "new", [], [], "Test")
    with patch.object(configs.repo, "save_config", wraps=configs.repo.save_config) as save:
        assert co.add_config(
            item,
            preset_name="one" if source == "preset" else None,
            shared_tasks=[{"name": "Task8"}, {"name": "Task8"}] if source == "shared" else None,
        ) == "new"
        save.assert_called_once()
    saved = configs.get_current_config()
    assert events == ["new"]
    assert tasks.current_tasks == saved.tasks
    assert len(saved.tasks) == count + 4
    assert len({task.item_id for task in saved.tasks}) == len(saved.tasks)
    assert saved.tasks[-1].item_id == "Post-Action"
    assert saved.interface_task_list_materialized
    if source == "preset":
        assert saved.tasks[3].task_option["level"]["value"] == "2"
    if source == "shared":
        assert saved.know_task == ["Task8", "Task8"]


def test_new_config_uses_target_bundle_defaults_before_activation(services, tmp_path):
    import json
    from unittest.mock import Mock, patch

    from app.desktop.coordinator import ServiceCoordinator
    from app.core.item import ConfigItem

    configs, tasks, _ = services
    path = tmp_path / "interface.json"
    target = {
        "interface_version": 2,
        "name": "Other",
        "controller": [{"name": "PC", "type": "Win32"}],
        "resource": [{"name": "Global"}],
        "task": [{"name": "OtherTask", "entry": "Start", "option": ["flag"]}],
        "option": {"flag": {"cases": [{"name": "on"}, {"name": "off"}]}},
        "preset": [{"name": "one", "task": [{"name": "OtherTask", "option": {"flag": "off"}}]}],
    }
    path.write_text(json.dumps(target), encoding="utf-8")
    co = ServiceCoordinator.__new__(ServiceCoordinator)
    co._config_service = configs
    co._task_service = tasks
    co._interface_path = tmp_path / "original.json"
    co._resolve_interface_path_from_bundle = Mock(return_value=path)
    co._view_signals = Mock()
    configs.signal_bus.config_changed.connect(lambda _: tasks.reload_interface(target))
    with patch.object(configs.repo, "save_config", wraps=configs.repo.save_config) as save:
        assert co.add_config(ConfigItem("New", "new", [], [], "Other"), preset_name="one") == "new"
        save.assert_called_once()
    saved = configs.get_current_config()
    assert saved.tasks[1].task_option["controller_type"] == "PC"
    assert saved.tasks[2].task_option["resource"] == "Global"
    assert saved.tasks[3].name == "OtherTask"
    assert saved.tasks[3].task_option["flag"] == {"value": "off"}
