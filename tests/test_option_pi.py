"""PI v2.13 options, with the same interface passed to UI, presets and Core."""

from copy import deepcopy
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QFileDialog

from app.common.constants import _CONTROLLER_, _PRETASK_
from app.core.model import CoreError
from app.core.plan import build_plan
from app.desktop.contracts import FormField
from app.presentation.options.form import FormViewModel
from app.view.task_interface.components.option_framework import OptionFormWidget
from app.view.task_interface.components.option_framework.items.checkbox import (
    CheckBoxOptionItem,
)
from app.view.task_interface.components.option_panels import PreTaskPanel
from app.view.task_interface.components.option_widget_mixin.controller_setting_mixin import (
    ControllerSettingWidget,
)
from app.widget.path_line_edit import PathLineEdit


def _state(editor, task_id):
    assert editor.options.select_task(editor.tasks.target, task_id)
    return FormViewModel(editor.options).snapshot()


def _task_form(editor):
    state = _state(editor, "T")
    form = OptionFormWidget()
    form.build_from_structure(state.structure, state.values)
    form.bind_fields(lambda key, value: editor.options.edit(state.binding, key, value))
    return form


def _credentials():
    return {
        "type": "input",
        "inputs": [
            {"name": "account", "default": "initial"},
            {"name": "password", "password": True},
        ],
        "pipeline_override": {"N": {"account": "{account}"}},
    }


def test_duplicate_preset_rows_apply_flat_values_only_on_selected_branches(editor):
    c, repo, _ = editor
    spec = c._task_service.interface
    spec["task"][0]["option"] = ["mode"]
    spec["option"].update(
        {
            "mode": {
                "type": "switch",
                "cases": [
                    {"name": "y", "option": ["login"]},
                    {"name": "n", "option": ["login"]},
                ],
            },
            "login": _credentials(),
        }
    )
    rows = [
        {
            "name": "Daily",
            "option": {
                "login": {"account": text, "password": "ignored", "extra": "unknown"},
                "mode": case,
                "_speedrun_config": "corrupt",
            },
        }
        for case, text in (("Yes", "one"), ("N", "two"))
    ]
    config = repo.get("A")
    before = deepcopy(config.to_dict())
    c._task_service.build_initial_tasks(config, spec, {"task": rows})
    assert repo.get("A").to_dict() == before
    first, second = config.tasks[3:5]
    assert first.item_id != second.item_id
    assert "ignored" not in str(config.to_dict()) and "corrupt" not in str(
        config.to_dict()
    )
    assert (
        first.task_option["mode"]["branches"]["n"]["login"]["value"]["account"]
        == "initial"
    )
    assert second.task_option["mode"]["branches"]["y"]["login"]["hidden"]
    assert [task.override for task in build_plan(config, spec).tasks] == [
        {"N": {"account": "one"}},
        {"N": {"account": "two"}},
    ]


def test_pretask_preset_absent_empty_and_explicit_order_and_filtering(editor):
    c, repo, _ = editor
    service = c._task_service
    spec = service.interface
    spec["pretask"] = [
        {"name": "skip", "exec": "one", "controller": ["Other"]},
        {"name": "before", "exec": "two", "option": ["login"]},
        {"name": "unlisted", "exec": "three"},
        {"name": "after", "exec": "four"},
        {"name": "disabled", "exec": "five"},
    ]
    spec["option"]["login"] = _credentials()
    preset = {
        "task": [{"name": "Daily"}],
        "pretask": [
            {"name": "after"},
            {"name": "unknown"},
            {"name": "skip"},
            {
                "name": "before",
                "option": {"login": {"account": "test", "password": "ignored"}},
            },
            {"name": "disabled", "enabled": False},
        ],
    }
    assert service.init_config_from_preset(preset)
    config = repo.get("A")
    plan = build_plan(config, spec)
    assert [(p.index, p.executable) for p in plan.pretasks] == [(1, "two"), (3, "four")]
    assert plan.pretasks[0].options is not None
    assert plan.pretasks[0].options["login"]["value"] == {
        "account": "test",
        "password": "",
    }
    assert plan.pretasks[1].options is None and not plan.tasks[0].override
    assert "ignored" not in str(config.to_dict())
    assert service.apply_preset({"task": preset["task"]})
    assert repo.get("A").tasks[0].task_option == config.tasks[0].task_option
    assert service.apply_preset({"task": preset["task"], "pretask": []})
    assert not build_plan(repo.get("A"), spec).pretasks


def test_pretask_without_fields_can_be_disabled_and_rollback_survives(editor):
    c, repo, _ = editor
    spec = c._task_service.interface
    spec["pretask"] = [{"exec": "filtered", "resource": ["Other"]}, {"exec": "plain"}]
    panel = PreTaskPanel(c.options, _state(c, _PRETASK_))
    assert list(panel.toggles) == [1]
    toggle = panel.toggles[1]
    assert toggle.isChecked() and [
        t.index for t in build_plan(repo.get("A"), spec).pretasks
    ] == [1]
    toggle.click()
    assert not build_plan(repo.get("A"), spec).pretasks
    with patch.object(c._config_repo, "save_config", return_value=False):
        toggle.click()
        assert not toggle.isChecked()
    assert c.select_config("B")
    _state(c, _PRETASK_)
    other = repo.load_config("B")
    toggle.click()
    assert not toggle.isChecked()
    assert repo.load_config("B") == other
    panel.deleteLater()


def test_path_fields_and_multifield_without_parent_label(editor):
    c, repo, _ = editor
    spec = c._task_service.interface
    spec["task"][0]["option"] = ["paths"]
    spec["option"]["paths"] = {
        "type": "input",
        "inputs": [
            {"name": "file", "input_type": "file", "verify": r".*[.]txt$"},
            {"name": "dir", "input_type": "directory"},
        ],
        "pipeline_override": {"Node": {"file": "{file}", "directory": "{dir}"}},
    }
    form = _task_form(c)
    editors = form.option_items["paths"].control_widget
    assert all(isinstance(item, PathLineEdit) for item in editors.values())
    file = editors["file"]
    folder = editors["dir"]
    file.setText("invalid")
    assert c.options.has_drafts
    with patch.object(QFileDialog, "open"):
        file.browse_button.click()
        assert file._picker.fileMode() == QFileDialog.FileMode.ExistingFile
        file._picker.reject()
        assert file.text() == "invalid"
        file.browse_button.click()
        file._picker.fileSelected.emit("D:/project/a.txt")
        assert not c.options.has_drafts
        folder.browse_button.click()
        assert folder._picker.fileMode() == QFileDialog.FileMode.Directory
        folder._picker.fileSelected.emit("D:/project")
    folder.setText(r"D:\does not exist\~")
    plan = build_plan(repo.get("A"), spec)
    assert plan.tasks[0].override["Node"] == {
        "file": "D:/project/a.txt",
        "directory": r"D:\does not exist\~",
    }
    form.deleteLater()
    reopened = _task_form(c)
    editors = reopened.option_items["paths"].control_widget
    assert editors["file"].text() == "D:/project/a.txt"
    with patch.object(QFileDialog, "open", side_effect=RuntimeError("no dialog")):
        editors["dir"].browse_button.click()
    editors["dir"].setText("new")
    assert (
        build_plan(repo.get("A"), spec).tasks[0].override["Node"]["directory"] == "new"
    )
    reopened.deleteLater()


def test_controller_defaults_and_same_label_cases_use_identifiers(editor):
    c, repo, _ = editor
    spec = c._task_service.interface
    spec["controller"][0]["option"] = ["mode"]
    spec["controller"].append({"name": "Other", "type": "Adb"})
    spec["option"]["mode"] = {
        "default_case": "b",
        "cases": [
            {"name": key, "label": "same", "pipeline_override": {"N": {"chosen": key}}}
            for key in ("a", "b")
        ],
    }
    _state(c, _CONTROLLER_)
    panel = ControllerSettingWidget(c)
    panel.create_settings()
    choice = panel.option_form.option_items["mode"].control_widget
    assert choice.currentIndex() == 1
    assert build_plan(repo.get("A"), spec).tasks[0].override["N"]["chosen"] == "b"
    choice.setCurrentIndex(0)
    assert build_plan(repo.get("A"), spec).tasks[0].override["N"]["chosen"] == "a"
    combo = panel.resource_setting_widgets["ctrl_combo"]
    combo.setCurrentIndex(combo.findData("Other"))
    assert "mode" not in panel.option_form.option_items
    assert not build_plan(repo.get("A"), spec).tasks[0].override
    combo.setCurrentIndex(combo.findData("Offline"))
    assert panel.option_form.option_items["mode"].current_value == "a"
    panel.deleteLater()


def test_checkbox_can_be_filled_incrementally_but_not_run_incomplete(editor):
    c, repo, _ = editor
    spec = c._task_service.interface
    spec["task"][0]["option"] = ["multi"]
    spec["option"]["multi"] = {
        "type": "checkbox",
        "min_count": 2,
        "max_count": 2,
        "cases": [{"name": key} for key in ("a", "b", "c")],
    }
    form = _task_form(c)
    item = form.option_items["multi"]
    assert isinstance(item, CheckBoxOptionItem)
    a, b, extra = item._toggle_buttons
    a.click()
    assert a.isChecked()
    with pytest.raises(CoreError, match="min 2"):
        build_plan(repo.get("A"), spec)
    b.click()
    extra.click()
    assert not extra.isChecked()
    assert build_plan(repo.get("A"), spec).tasks[0].options["multi"]["value"] == [
        "a",
        "b",
    ]
    assert not c.options.edit(
        c.options.binding, FormField(("multi",), kind="checkbox"), ["a", "a"]
    )
    form.deleteLater()


def test_password_migration_and_nested_origin_branch_survive_a_sibling_edit(editor):
    c, repo, _ = editor
    service = c._task_service
    spec = service.interface
    spec["option"].update(
        {
            "mode": {
                "type": "switch",
                "cases": [{"name": "Y", "option": ["login"]}, {"name": "N"}],
            },
            "login": _credentials(),
        }
    )
    spec["task"][0]["option"] = ["mode"]
    service.default_option = service.gen_default_option()
    raw = repo.get("A")
    task = next(t for t in raw.tasks if t.item_id == "T")
    task.task_option["mode"] = {
        "value": "Y",
        "branches": {
            "Y": {"login": {"value": {"account": "old", "password": "plain secret"}}}
        },
    }
    assert repo.save_config("A", raw.to_dict())
    assert service.on_config_changed("A")
    assert "plain secret" not in repr(repo.load_config("A"))
    state = _state(c, "T")
    assert c.options.edit(
        state.binding, FormField(("mode", "Yes", "login"), "account", "input"), "new"
    )
    branches = c.options.get_options()["mode"]["branches"]
    assert list(branches) == ["Y"]
    assert branches["Y"]["login"]["value"] == {
        "account": "new",
        "password": "plain secret",
    }
    assert "plain secret" not in repr(repo.load_config("A"))
    assert "plain secret" not in repr(build_plan(repo.get("A"), spec).tasks[0].options)


def test_editing_a_sibling_preserves_a_flat_field_named_value(editor):
    c, repo, _ = editor
    service = c._task_service
    spec = service.interface
    spec["task"][0]["option"] = ["details", "shortcut"]
    spec["option"].update({
        "details": {
            "type": "input", "inputs": [{"name": "value"}, {"name": "user"}]
        },
        "shortcut": {"type": "hotkey", "hotkeys": [{"name": "value"}]},
    })
    service.default_option = service.gen_default_option()
    raw = repo.get("A")
    task = next(t for t in raw.tasks if t.item_id == "T")
    task.task_option.update({
        "details": {"value": "original", "user": "first"},
        "shortcut": {"value": {"value": "Ctrl+Q"}},
    })
    assert repo.save_config("A", raw.to_dict())
    assert service.on_config_changed("A")
    form = _task_form(c)
    fields = form.option_items["details"].control_widget
    assert fields["value"].text() == "original"
    assert fields["user"].text() == "first"
    assert form.option_items["shortcut"].current_value == {"value": "Ctrl+Q"}
    fields["user"].setText("second")
    assert c.options.flush(c.tasks.target)
    saved = next(t for t in repo.get("A").tasks if t.item_id == "T")
    assert saved.task_option["details"]["value"] == {
        "value": "original", "user": "second"
    }


def test_first_edit_on_an_implicit_switch_branch_is_restored(editor):
    c, repo, _ = editor
    spec = c._task_service.interface
    spec["controller"][0]["option"] = ["mode"]
    spec["option"].update({
        "mode": {
            "type": "switch", "default_case": "Y",
            "cases": [{"name": "N"}, {"name": "Y", "option": ["login"]}],
        },
        "login": _credentials(),
    })

    def fields(panel):
        mode = panel.option_form.option_items["mode"]
        assert mode.current_value == "Yes"
        return mode.get_child_widgets_for_value("Yes")[0].control_widget

    _state(c, _CONTROLLER_)
    first = ControllerSettingWidget(c)
    first.create_settings()
    fields(first)["account"].setText("active")
    fields(first)["password"].setText("never public")
    first.deleteLater()
    _state(c, _CONTROLLER_)
    second = ControllerSettingWidget(c)
    second.create_settings()
    assert fields(second)["account"].text() == "active"
    assert "never public" not in str(repo.load_config("A"))
    assert build_plan(repo.get("A"), spec).tasks[0].override["N"]["account"] == "active"
    second.deleteLater()
