from copy import deepcopy

import pytest

from app.core.item import ConfigItem, TaskItem
from app.core.model import CoreError, RunMode
from app.core.plan import build_plan


@pytest.fixture
def source():
    def layer(name):
        return {
            "type": "select",
            "cases": [
                {
                    "name": "go",
                    "pipeline_override": {"N": {"param": {name: [1], "winner": name}}},
                }
            ],
        }

    interface = {
        "controller": [{"name": "phone", "type": "Adb", "option": ["controller"]}],
        "resource": [{"name": "local", "path": ["res"], "option": ["resource-value"]}],
        "setting": [{"option": ["settings"]}],
        "task": [
            {
                "name": "Daily",
                "entry": "one",
                "option": ["task-value"],
                "pipeline_override": {"N": {"param": {"base": 1, "winner": "base"}}},
            },
            {"name": "Hidden", "entry": "hidden", "controller": ["PC"]},
        ],
        "option": {
            k: layer(k)
            for k in ("settings", "controller", "resource-value", "task-value")
        },
    }
    config = ConfigItem(
        "demo",
        "A",
        [
            TaskItem(
                "phone",
                "Controller",
                True,
                {
                    "controller_type": {"value": "phone"},
                    "controller_options": {"controller": {"value": "go"}},
                },
            ),
            TaskItem(
                "res",
                "Resource",
                True,
                {
                    "resource": "local",
                    "resource_options": {"resource-value": {"value": "go"}},
                    "setting_options": {"settings": {"value": "go"}},
                },
            ),
            TaskItem("Daily", "one", True, {"task-value": {"value": "go"}}),
            TaskItem("Daily", "off", False, {}),
            TaskItem("Hidden", "hide", True, {}),
            TaskItem("Daily", "two", True, {"task-value": {"value": "none"}}),
        ],
        [],
        "demo",
    )
    return config, interface


def test_merge_order_and_copy_boundaries(source):
    config, interface = source
    original = deepcopy(config.to_dict())
    plan = build_plan(config, interface)
    assert [t.task.item_id for t in plan.tasks] == ["one", "two"]
    data = plan.tasks[0].override["N"]["param"]
    assert data == {
        "settings": [1],
        "resource-value": [1],
        "controller": [1],
        "base": 1,
        "task-value": [1],
        "winner": "task-value",
    }
    assert plan.tasks[1].override["N"]["param"]["winner"] == "base"
    assert config.to_dict() == original
    data["settings"].append(2)
    interface["controller"][0]["type"] = "changed"
    config.tasks[2].task_option.clear()
    assert plan.tasks[1].override["N"]["param"]["settings"] == [1]
    assert plan.tasks[0].options["task-value"]["value"] == "go"
    assert plan.device.controller["type"] == "Adb"


def test_previews_never_decrypt_password_fields(source, monkeypatch):
    config, interface = source
    interface["option"]["auth"] = {
        "type": "input",
        "inputs": [{"name": "password", "password": True}],
        "pipeline_override": {"N": {"param": {"value": "{password}"}}},
    }
    interface["task"][0]["option"].append("auth")
    config.tasks[2].task_option["auth"] = {"value": {"password": "private-data"}}
    monkeypatch.setattr(
        "app.core.utils.option_secret._crypto_manager",
        lambda: pytest.fail("preview read the key"),
    )
    plan = build_plan(config, interface)
    assert "private-data" not in str(plan.tasks[0].override)
    assert "private-data" not in str(plan.tasks[0].options)
    assert "private-data" not in repr(plan)


def test_uses_original_pretask_index(source):
    config, interface = source
    interface["pretask"] = [
        {"controller": "PC", "exec": "skip"},
        {"exec": "do", "option": ["settings"]},
    ]
    config.tasks.insert(
        0,
        TaskItem(
            "pre",
            "PreTask",
            True,
            {
                "pretask_entries": [{}, {"options": {"settings": {"value": "go"}}}],
            },
        ),
    )
    plan = build_plan(config, interface)
    assert [(p.index, p.executable) for p in plan.pretasks] == [(1, "do")]
    assert plan.pretasks[0].options == {"settings": {"value": "go"}}


def test_modes_keep_checked_hidden_and_start_semantics(source):
    def ids(mode):
        return [p.task.item_id for p in build_plan(*source, mode).tasks]

    assert ids(RunMode(task_id="off")) == []
    assert ids(RunMode(task_id="hide")) == []
    assert ids(RunMode(task_id="two")) == ["two"]
    assert ids(RunMode(start_from="off")) == ["two"]
    result = build_plan(*source, RunMode(start_from="missing"))
    assert result.warnings == ("START_TASK_NOT_FOUND",)
    assert len(result.tasks) == 2
    with pytest.raises(CoreError) as failure:
        build_plan(*source, RunMode(task_id="missing"))
    assert failure.value.code == "INVALID_TASK"


def test_controller_validation_is_side_effect_free(source):
    config, interface = source
    interface["controller"].clear()
    old = deepcopy(config.to_dict())
    with pytest.raises(CoreError) as failure:
        build_plan(config, interface)
    assert failure.value.code == "INVALID_CONTROLLER"
    assert old == config.to_dict()


def test_readonly_interface_merges_imports_without_touching_sources(tmp_path):
    from app.core.config.interface import InterfaceDocument

    main = tmp_path / "interface.jsonc"
    text = '{"name":"pkg","import":["tasks.json"],"agent":{"embedded":false}}'
    main.write_text(text, encoding="utf8")
    (tmp_path / "CFA_setting.json").write_text('{"update_flag":"1","embedded":true}')
    (tmp_path / "tasks.json").write_text('{"task":[{"name":"one","entry":"Test"}]}')
    result = InterfaceDocument(tmp_path).get_interface()
    assert result["task"][0]["entry"] == "Test"
    assert result["agent"]["embedded"] is True
    assert main.read_text(encoding="utf8") == text
