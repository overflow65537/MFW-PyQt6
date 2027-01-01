from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from app.common.constants import _PRETASK_, _RESOURCE_, POST_ACTION
from app.desktop.contracts import FormField
from app.presentation.options.form import FormViewModel
from app.view.task_interface.components.option_panels import (
    PostActionPanel,
    PreTaskPanel,
    ResourcePanel,
)


def select(c, name):
    assert c.options.select_task(c.tasks.target, name)
    return FormViewModel(c.options).snapshot()


def test_post_actions_are_exclusive_and_failed_text_never_leaks(editor):
    c, _, _ = editor
    state = select(c, POST_ACTION)
    with patch.object(
        c._config_repo, "save_config", wraps=c._config_repo.save_config
    ) as save:
        panel = PostActionPanel(c.options, c.configs, state)
        save.assert_not_called()
        panel.action_boxes["run_other"].setChecked(True)
        save.assert_called_once()
        assert panel.configs.isEnabled()
        panel.action_boxes["shutdown"].setChecked(True)
        assert not panel.action_boxes["run_other"].isChecked()
        assert not panel.configs.isEnabled()
        panel.action_boxes["run_program"].setChecked(True)
        save.return_value = False
        panel.program_args.setText("draft")
        panel.action_boxes["none"].setChecked(True)
        assert not panel.action_boxes["none"].isChecked()
        assert panel.action_boxes["run_program"].isChecked()
    panel.action_boxes["always_run"].setChecked(True)
    saved = c.options.get_options()["post_action"]
    assert saved["always_run"] and saved["shutdown"]
    assert not saved["program_args"] and not saved["target_config"]
    assert c.options.flush(c.tasks.target)
    assert c.options.get_options()["post_action"]["program_args"] == "draft"
    assert c.select_config("B")
    assert select(c, POST_ACTION)
    panel.action_boxes["run_program"].setChecked(False)
    assert c.options.get_options() == {}
    panel.deleteLater()


def test_resource_ui_uses_names_and_rebuilds_only_dependent_fields(editor):
    c, repo, _ = editor
    spec = c._task_service.interface
    spec["resource"] = [
        {"name": "Default", "label": "Same", "option": ["first"]},
        {"name": "Next", "label": "Same", "option": ["second"]},
        {"name": "Hidden", "controller": "other"},
    ]
    spec["setting"] = [{"label": "Basic", "option": ["global"]}]
    spec["option"].update(
        {
            name: {"type": "input", "inputs": [{"name": "v"}]}
            for name in ("first", "second", "global")
        }
    )
    state = select(c, _RESOURCE_)
    with patch.object(
        c._config_repo, "save_config", wraps=c._config_repo.save_config
    ) as save:
        panel = ResourcePanel(c.options, state, lambda *_: None)
        assert panel.combo.count() == 2
        save.assert_not_called()
        combo = panel.combo
        before = panel.forms[0]
        before.option_items["first"].control_widget["v"].setText("one")
        panel.forms[1].option_items["global"].control_widget["v"].setText("common")
        save.reset_mock()
        combo.setCurrentIndex(1)
        save.assert_called_once()
        assert panel.combo is combo
        assert "second" in panel.forms[0].option_items
        assert c.options.binding.resource == "Next"
        assert (
            panel.forms[1].option_items["global"].control_widget["v"].text() == "common"
        )
        before.option_items["first"].control_widget["v"].setText("late")
        save.assert_called_once()
        save.return_value = False
        combo.setCurrentIndex(0)
        assert combo.currentIndex() == 1
    resource = next(t for t in repo.get("A").tasks if t.item_id == _RESOURCE_)
    assert resource.task_option["resource_options"]["first"]["value"]["v"] == "one"
    assert resource.task_option["resource_options"]["first"]["hidden"]
    panel.deleteLater()


def test_pretask_keys_and_settings_are_bound_to_their_original_config(editor):
    c, _, _ = editor
    spec = c._task_service.interface
    spec["pretask"] = [
        {"name": "one", "option": ["key"]},
        {"name": "two", "option": ["key"]},
    ]
    spec["option"]["key"] = {"type": "input", "inputs": [{"name": "v"}]}
    state = select(c, _PRETASK_)
    panel = PreTaskPanel(c.options, state)
    panel.form.option_items["entry_1_key"].control_widget["v"].setText("2")
    entries = c.options.get_options()["pretask_entries"]
    assert entries[1]["options"]["key"]["value"] == {"v": "2"}
    assert "key" not in entries[0]["options"]
    assert c.select_config("B")
    select(c, _PRETASK_)
    before = c.options.get_options()
    panel.form.option_items["entry_0_key"].control_widget["v"].setText("1")
    assert c.options.get_options() == before
    panel.deleteLater()
    QApplication.processEvents()


def test_rule_saves_do_not_enable_it_or_carry_failed_cron_text(editor):
    c, _, _ = editor
    api = c.options
    binding = api.binding
    old = api.get_current_speedrun_config()
    cfg = api.get_current_speedrun_config()
    cfg["rule"]["limit"] = 4
    assert not api.edit(
        binding, FormField(("expression",), kind="input", area="rule"), "not valid"
    )
    assert api.update_speedrun_config(binding, cfg)
    updated = api.get_current_speedrun_config()
    assert updated["rule"]["limit"] == 4
    assert not updated["enabled"]
    assert updated["rule"]["expression"] == old["rule"]["expression"]
    assert c.select_config("B")
    select(c, "T")
    assert not api.update_speedrun_config(binding, cfg)
