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
        return [p.task.item_id for p in build_plan(*source, mode=mode).tasks]

    assert ids(RunMode(task_id="off")) == []
    assert ids(RunMode(task_id="hide")) == []
    assert ids(RunMode(task_id="two")) == ["two"]
    assert ids(RunMode(start_from="off")) == ["two"]
    result = build_plan(*source, mode=RunMode(start_from="missing"))
    assert result.warnings == ("START_TASK_NOT_FOUND",)
    assert len(result.tasks) == 2
    with pytest.raises(CoreError) as failure:
        build_plan(*source, mode=RunMode(task_id="missing"))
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


def test_scope_defaults_follow_declared_order_without_touching_storage(source):
    config, interface = source
    for item in config.tasks:
        item.task_option.pop("controller_options", None)
        item.task_option.pop("resource_options", None)
        item.task_option.pop("setting_options", None)
    interface["task"][0].pop("pipeline_override")
    interface["option"]["settings"]["cases"][0]["option"] = ["extra", "disabled"]
    interface["option"]["extra"] = {
        "type": "input", "inputs": [{"name": "n", "default": "10", "pipeline_type": "int"}],
        "pipeline_override": {"N": {"param": {"extra": "{n}"}}},
    }
    interface["option"]["disabled"] = {
        "resource": ["foreign"], "cases": [{"name": "on", "option": ["other"]}]
    }
    interface["option"]["other"] = {
        "cases": [{"name": "x", "pipeline_override": {"Bad": {"enabled": True}}}]
    }
    before = deepcopy(config.to_dict())
    plan = build_plan(config, interface)
    first, second = plan.tasks
    assert "Bad" not in first.override
    assert first.override["N"]["param"] == {
        "winner": "task-value", "extra": 10, "settings": [1], "controller": [1],
        "resource-value": [1], "task-value": [1],
    }
    assert second.override["N"]["param"]["winner"] == "controller"
    assert config.to_dict() == before


@pytest.mark.parametrize("value", [None, [], ["missing", "a"], ["a", "a"]])
def test_missing_invalid_and_duplicate_selections_do_not_satisfy_minimum(source, value):
    config, interface = source
    interface["option"]["controller"] = {
        "type": "checkbox", "cases": [{"name": "a"}, {"name": "b"}], "min_count": 2
    }
    saved = config.tasks[0].task_option["controller_options"]
    if value is None:
        saved.clear()
    else:
        saved["controller"]["value"] = value
    with pytest.raises(CoreError, match="min 2"):
        build_plan(config, interface)
    interface["option"]["controller"]["resource"] = ["foreign"]
    assert build_plan(config, interface).tasks


def test_cycles_are_cut_on_each_path_without_suppressing_sibling_defaults(source):
    config, interface = source
    interface["task"][0]["option"] = ["mode"]
    interface["option"]["mode"] = {
        "type": "checkbox", "default_case": ["b", "a"],
        "cases": [{"name": k, "option": ["shared"]} for k in ("a", "b")],
    }
    interface["option"]["shared"] = {
        "type": "switch", "default_case": "Yes",
        "cases": [{"name": "n"}, {"name": "Y", "option": ["mode"]}],
    }
    tree = build_plan(config, interface).tasks[0].options["mode"]["branches"]
    assert list(tree) == ["a", "b"]
    assert tree["a"]["shared"] == tree["b"]["shared"] == {"value": "Y"}
    assert tree["a"]["shared"] is not tree["b"]["shared"]


def test_import_replaces_whole_option_and_rejects_invalid_strict_imports(tmp_path):
    import json

    from app.core.config.interface import InterfaceDocument

    main = {"name": "test", "option": {"item": {"type": "input", "inputs": [{"name": "x"}]}}}
    path = tmp_path / "interface.json"
    for invalid in ["file", [None], [""], ["missing.json"], ["other.json"]]:
        path.write_text(json.dumps({**main, "import": invalid}))
        (tmp_path / "other.json").write_text('{"option": []}')
        with pytest.raises((OSError, ValueError)):
            InterfaceDocument(tmp_path, strict_imports=True)
        assert "inputs" in InterfaceDocument(tmp_path).get_interface()["option"]["item"]
    (tmp_path / "other.json").write_text('{"option":{"item":{"cases":[{"name":"Y"}]}}}')
    item = InterfaceDocument(tmp_path, strict_imports=True).get_interface()["option"]["item"]
    assert "inputs" not in item and "type" not in item
    assert item["cases"][0]["name"] == "Y"


@pytest.mark.parametrize("use_vk,expected", [(True, 65), (False, 30)])
def test_linux_keymap_uses_saved_device_mode_on_every_layer(source, use_vk, expected):
    config, interface = source
    interface["controller"][0].update(type="Linux", linux={"use_win32_vk_code": not use_vk})
    config.tasks[0].task_option["phone"] = {"use_win32_vk_code": use_vk}
    for entry in config.tasks:
        entry.task_option.pop("controller_options", None)
        entry.task_option.pop("task-value", None)
    for key in ("controller", "task-value"):
        interface["option"][key] = {
            "type": "hotkey", "hotkeys": [{"name": "action", "default": "A"}],
            "pipeline_override": {key: {"key": "{action}.primary"}},
        }
    result = build_plan(config, interface).tasks[0].override
    assert result["controller"]["key"] == result["task-value"]["key"] == expected


def test_only_declared_fields_enter_the_active_tree_and_pretask_arguments(source):
    config, interface = source
    interface["option"]["login"] = {
        "type": "input", "inputs": [{"name": "user"}],
        "pipeline_override": {"Login": {"user": "{user}"}},
    }
    interface["task"][0]["option"] = ["login"]
    config.tasks[2].task_option["login"] = "legacy"
    interface["pretask"] = [{"exec": "unused", "option": ["login"]}]
    config.tasks.insert(0, TaskItem("pre", "PreTask", True, {"pretask_entries": [
        {"options": {"login": {"user": "visible", "retired": "old secret"}}}
    ]}))
    plan = build_plan(config, interface)
    assert plan.tasks[0].override["Login"] == {"user": "legacy"}
    assert plan.pretasks[0].options == {"login": {"value": {"user": "visible"}}}


def test_interface_does_not_add_ui_labels_to_pipeline_payloads(tmp_path):
    import json

    from app.core.config.interface import InterfaceDocument

    payload = {"N": {"custom_action_param": {"name": "flag", "description": "note.md"}}}
    raw = {"option": {"item": {"cases": [{"name": "Y", "pipeline_override": payload}]}}}
    (tmp_path / "interface.json").write_text(json.dumps(raw))
    (tmp_path / "note.md").write_text("not pipeline data")
    case = InterfaceDocument(tmp_path).get_interface()["option"]["item"]["cases"][0]
    assert case["label"] == "Y"
    assert case["pipeline_override"] == payload


def test_legacy_resource_root_value_precedes_unedited_default(source):
    config, interface = source
    interface["option"]["resource-value"]["cases"].append({
        "name": "alternate", "pipeline_override": {"N": {"old": True}},
    })
    options = config.tasks[1].task_option
    options.pop("resource_options")
    options["resource-value"] = "alternate"
    assert build_plan(config, interface).tasks[0].override["N"]["old"] is True
    options["resource_options"] = {"resource-value": "go"}
    assert "old" not in build_plan(config, interface).tasks[0].override["N"]
