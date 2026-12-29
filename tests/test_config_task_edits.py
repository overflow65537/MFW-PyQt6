from copy import deepcopy

import pytest

from app.common.constants import _RESOURCE_
from app.core.item import CoreSignalBus
from app.core.service.config_service import ConfigService, JsonConfigRepository
from app.core.service.option_service import OptionService
from app.core.service.task_service import TaskService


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
    bus = CoreSignalBus()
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
    from app.view.task_interface.components.list_widget import TaskDragListWidget

    _, tasks, options = services
    tasks.interface["task"][0]["resource"] = ["b"]
    task = tasks.get_tasks()[3]
    assert tasks.update_task_checked(task.item_id, True)
    assert tasks.get_task(task.item_id).is_hidden
    assert not TaskDragListWidget._should_include(None, tasks.get_task(task.item_id))
    assert options.update_resource_selection("B")
    assert tasks.reorder_tasks([task.item_id])
    assert TaskDragListWidget._should_include(None, tasks.get_task(task.item_id))


def test_reading_another_bundle_does_not_migrate_with_active_interface(services):
    from app.core.item import ConfigItem

    configs, tasks, _ = services
    old = ConfigItem("Other", "other", [], [], "Bundle B", global_options={"flag": "on"})
    old.interface_task_list_materialized = True
    configs.save_config("other", old)
    raw = configs.repo.load_config("other")
    assert configs.get_config("other").tasks == []
    assert configs.repo.load_config("other") == raw
    configs.current_config_id = "other"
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
