"""Desktop field validation, failed drafts and manual preflight."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from app.desktop.contracts import FormField

PAIR = {
    "type": "input",
    "label": "Credentials",
    "inputs": [
        {"name": "account", "verify": r"^\d+$", "default": "0"},
        {"name": "memo", "multiline": True},
        {"name": "password", "password": True},
    ],
}
CHOICE = {
    "type": "select",
    "cases": [{"name": "a", "option": "pair"}, {"name": "b", "option": "pair"}],
    "default_case": "a",
}


@pytest.fixture
def form(editor):
    c, repo, _ = editor
    service = c._task_service
    service.interface["option"].update({"choice": CHOICE, "pair": PAIR})
    service.interface["task"][0]["option"] = ["choice"]
    task = c.tasks.get_task("T")
    task.task_option["choice"] = {
        "value": "a",
        "branches": {
            "a": {"pair": {"value": {"account": "0", "memo": "old"}}},
            "b": {"pair": {"value": {"account": "2", "memo": "keep"}}},
        },
    }
    assert service.update_task(task)
    assert c.options.select_task(c.tasks.target, "T")
    return c, repo, c.options.binding


def field(key, case="a"):
    return FormField(
        ("choice", case, "pair"), key, kind="inputs", secret=key == "password"
    )


def entry(values, case="a"):
    return values["choice"]["branches"][case]["pair"]["value"]


def test_switching_parent_saves_visibility_and_preserves_both_branches(form):
    c, repo, binding = form
    choice = FormField(("choice",), kind="combobox")
    for case, hidden in (("b", "a"), ("a", "b")):
        assert c.options.edit(binding, choice, case)
        saved = next(t for t in repo.get("A").tasks if t.item_id == "T").task_option
        branches = saved["choice"]["branches"]
        assert branches[hidden]["pair"]["hidden"] is True
        assert "hidden" not in branches[case]["pair"]
        assert entry(saved)["memo"] == "old"
        assert entry(saved, "b")["memo"] == "keep"


def test_one_failed_input_is_not_written_by_its_sibling(form):
    c, repo, binding = form
    api = c.options
    with patch.object(c._config_repo, "save_config", return_value=False):
        assert not api.edit(binding, field("account"), "35")
    assert entry(api.get_options())["account"] == "0"
    assert entry(api.form_values(binding))["account"] == "35"
    assert api.edit(binding, field("memo"), "x\ny")
    persisted = next(t for t in repo.get("A").tasks if t.item_id == "T").task_option
    assert entry(persisted) == {"account": "0", "memo": "x\ny"}
    assert entry(persisted, "b") == {"account": "2", "memo": "keep"}
    assert api.has_drafts
    assert api.select_task(c.tasks.target, "Controller")
    assert c._check_manual("A", "T", c.tasks.target) is None
    assert api.current_task_id == "Controller"
    assert not api.has_drafts
    assert entry(c.tasks.get_task("T").task_option)["account"] == "35"


def test_invalid_draft_blocks_all_manual_starts_before_cleanup(form):
    c, _, binding = form
    assert not c.options.edit(binding, field("account"), "bad")
    with (
        patch.object(c._instances, "start_result", AsyncMock()) as start,
        patch.object(c.get_runtime_context("A"), "stop", AsyncMock()) as stop,
    ):
        assert not asyncio.run(c.runtime.request_start("A"))
        assert not asyncio.run(c.runtime.restart(c.tasks.target))
        assert not asyncio.run(c.runtime.request_start("A", "T", target=c.tasks.target))
        assert not asyncio.run(
            c.runtime.request_start("A", start_task_id="T", target=c.tasks.target)
        )
        start.assert_not_called()
        stop.assert_not_called()
    assert c.options.edit(binding, field("account"), "12")
    assert not c.options.has_drafts


def test_wrong_branch_type_or_deleted_field_is_rejected(form):
    c, repo, binding = form
    before = repo.load_config("A")
    assert not c.options.edit(binding, field("account", "b"), "8")
    assert not c.options.edit(binding, field("unknown"), "1")
    assert not c.options.edit(binding, FormField(("choice",), kind="switch"), "Yes")
    assert not c.options.edit(binding, FormField(("choice",), kind="combobox"), "gone")
    assert before == repo.load_config("A")


def test_stale_field_event_stays_on_original_configuration(form):
    c, repo, binding = form
    c.options.select_task(c.tasks.target, "Controller")
    assert c.options.select_task(c.tasks.target, "T")
    assert c.options.binding != binding
    assert not c.options.edit(binding, field("memo"), "late")
    assert entry(c.options.get_options())["memo"] == "old"
    assert entry(c.options.form_values(c.options.binding))["memo"] == "late"
    assert c.select_config("B")
    assert c.options.select_task(c.tasks.target, "T")
    before = repo.load_config("B")
    assert not c.options.edit(binding, field("account"), "5")
    assert c._check_manual("B", None, c.tasks.target) is None
    assert before == repo.load_config("B")
    assert c.options.has_drafts


def test_password_never_in_events_or_sibling_saves(form):
    c, repo, binding = form
    events = []
    c._core_signals.option_updated.connect(events.append)
    assert c.options.edit(binding, field("password"), "dummy test value")
    assert "dummy test value" not in repr(events) + repr(repo.load_config("A"))
    assert entry(c.options.get_options())["password"] == "dummy test value"
    assert c.options.edit(binding, field("password"), "")
    assert entry(c.options.get_options())["password"] == ""


def test_option_delta_from_real_widgets_does_not_submit_other_dirty_fields(form):
    from app.presentation.options.form import FormViewModel
    from app.view.task_interface.components.option_framework.option_form_widget import (
        OptionFormWidget,
    )

    c, _, binding = form
    model = FormViewModel(c.options)
    state = model.snapshot()
    widget = OptionFormWidget()
    widget.build_from_structure(state.structure, state.values)
    changes = []

    def submit(key, value):
        changes.append(key)
        return model.edit(state.binding, key, value)

    widget.bind_fields(submit)
    assert not changes
    parent = widget.option_items["choice"]
    fields = parent.get_child_widgets_for_value("a")[0].control_widget
    fields["account"].setText("invalid")
    fields["memo"].setPlainText("line 1\nline 2")
    assert len(changes) == 2
    assert changes == [field("account"), field("memo")]
    assert entry(c.options.get_options()) == {"account": "0", "memo": "line 1\nline 2"}
    assert entry(c.options.form_values(binding))["account"] == "invalid"
    widget.deleteLater()


def test_nested_refill_never_unblocks_an_outer_editor_or_logs_invalid_values(form):
    from PySide6.QtCore import QSignalBlocker

    from app.presentation.options.form import FormViewModel
    from app.view.task_interface.components.option_framework.items import combobox
    from app.view.task_interface.components.option_framework.option_form_widget import (
        OptionFormWidget,
    )

    c, _, _ = form
    state = FormViewModel(c.options).snapshot()
    widget = OptionFormWidget()
    widget.build_from_structure(state.structure, state.values)
    parent = widget.option_items["choice"]
    child = parent.get_child_widgets_for_value("a")[0]
    text = child.control_widget["memo"]
    with QSignalBlocker(text), QSignalBlocker(parent.control_widget):
        parent.set_value("a")
        child.set_value({"memo": "refill"})
        assert text.signalsBlocked() and parent.control_widget.signalsBlocked()
    assert not text.signalsBlocked() and not parent.control_widget.signalsBlocked()
    with patch.object(combobox.logger, "warning") as warning:
        parent.set_value({"branches": {"password": "invalid field payload"}})
        assert warning.called
        assert "invalid field payload" not in repr(warning.call_args_list)
    widget.deleteLater()


def test_other_fields_do_not_change_falsy_siblings_or_recreate_old_branches(form):
    c, _, binding = form
    api = c.options
    service = c._task_service
    spec = service.interface
    spec["task"][0]["option"] += ["pick", "switch", "key", "text"]
    spec["option"].update(
        {
            "pick": {
                "type": "checkbox",
                "cases": [{"name": "a"}, {"name": "b"}],
                "max_count": 1,
            },
            "switch": {"type": "switch", "cases": [{"name": "Y"}, {"name": "N"}]},
            "key": {"type": "hotkey", "hotkeys": [{"name": "a"}]},
            "text": {
                "type": "input",
                "inputs": [{"name": "zero"}, {"name": "false"}, {"name": "empty"}],
            },
        }
    )
    task = c.tasks.get_task("T")
    task.task_option["text"] = {"value": {"zero": 0, "false": False, "empty": "test"}}
    assert service.update_task(task)
    assert api.edit(binding, FormField(("text",), "empty", "input"), "")
    assert api.edit(binding, FormField(("key",), "a", "hotkey"), "Ctrl+A")
    assert api.edit(binding, FormField(("pick",), kind="checkbox"), [])
    assert not api.edit(binding, FormField(("pick",), kind="checkbox"), ["a", "b"])
    assert api.edit(binding, FormField(("switch",), kind="switch"), "No")
    assert api.edit(binding, FormField(("choice",), kind="combobox"), "b")
    assert api.edit(binding, field("memo", "b"), "")
    assert not api.edit(binding, field("memo"), "blocked")
    assert not api.has_drafts
    values = api.get_options()
    assert entry(values)["memo"] == "old" and entry(values, "b")["memo"] == ""
    assert values["key"]["value"]["a"] == "Ctrl+A"
    assert values["text"]["value"] == {"zero": 0, "false": False, "empty": ""}
    assert values["text"]["value"]["false"] is False
    assert values["pick"]["value"] == []
    assert values["switch"]["value"] == "No"


def test_stale_batches_cannot_mount_old_fields_or_clear_unread(form, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from app.view.task_interface.components.option_widget import OptionWidget

    c, _, _ = form
    c._task_service.interface["option"]["note"] = PAIR
    c._task_service.interface["task"][0]["option"] = ["choice", "pair", "note"]
    assert c.options.select_task(c.tasks.target, "T")
    QApplication.processEvents()
    widget = OptionWidget(c)
    callbacks = []
    monkeypatch.setattr(widget, "_continue_render", callbacks.append)
    monkeypatch.setattr(widget, "_BATCH_SECONDS", 0)
    widget.show()
    widget._on_options_loaded()
    first = callbacks.pop()
    widget.on_task_opened("T")
    assert len(widget.option_form_widget.option_items) == 1
    assert c.options.select_task(c.tasks.target, "Controller")
    QApplication.processEvents()
    controller = widget._panel
    assert controller is not None
    first()
    assert widget._panel is controller
    assert not widget.option_form_widget.option_items
    assert c.options.select_task(c.tasks.target, "T")
    QApplication.processEvents()
    with patch.object(
        c.tasks, "mark_options_read", wraps=c.tasks.mark_options_read
    ) as read:
        first()
        assert len(widget.option_form_widget.option_items) == 1
        assert widget._panel is None
        current = callbacks.pop()
        current()
        assert len(widget.option_form_widget.option_items) == 2
        while callbacks:
            callbacks.pop()()
        assert "choice" in widget.option_form_widget.option_items
        read.assert_not_called()
        widget.on_task_opened("T")
        read.assert_called_once()
        widget.reset()
        first()
        assert not widget.option_form_widget.option_items
        assert widget.option_area_card.loading.started is None
    widget.close()
    widget.deleteLater()


def test_controller_mapping_refresh_keeps_description_and_focus(editor):
    from PySide6.QtWidgets import QApplication

    from app.view.task_interface.components.option_widget_mixin.controller_setting_mixin import (
        ControllerSettingWidget,
    )

    from app.view.task_interface.components.option_widget import OptionWidget

    c, _, _ = editor
    spec = c._task_service.interface
    spec["controller"].append(
        {"name": "Mobile", "type": "Adb", "description": "Controller details"}
    )
    spec["resource"][0]["controller"] = "Offline"
    spec["resource"].append(
        {
            "name": "MobileResource",
            "controller": "Mobile",
            "description": "Resource details",
        }
    )
    widget = OptionWidget(c)
    widget.show()
    assert c.options.select_task(c.tasks.target, "Controller")
    QApplication.processEvents()
    panel = widget._panel
    assert isinstance(panel, ControllerSettingWidget)
    combo = panel.resource_setting_widgets["ctrl_combo"]
    combo.setFocus()
    with patch.object(
        c._config_repo, "save_config", wraps=c._config_repo.save_config
    ) as save:
        combo.setCurrentIndex(combo.findData("Mobile"))
        QApplication.processEvents()
        save.assert_called_once()
    assert c.options.binding.resource == "MobileResource"
    assert widget._panel is panel
    assert "Controller details" in widget.description_content.text()
    assert "Resource details" not in widget.description_content.text()
    assert combo.hasFocus()
    widget.close()
    widget.deleteLater()


def test_remove_task_drops_only_its_drafts_and_rejects_late_text(form):
    c, _, binding = form
    assert not c.options.edit(binding, field("account"), "invalid")
    assert c.options.has_drafts
    assert c.tasks.remove(c.tasks.target, "T")
    assert not c.options.has_drafts
    assert not c.options.edit(binding, field("account"), "late")
    assert not c.options.has_drafts


def test_input_method_commit_survives_motion_change_without_saving_preedit(form):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QInputMethodEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from app.common.fluent_tooltip import _BorderlessToolTip
    from app.presentation.options.form import FormViewModel
    from app.view.task_interface.components.option_framework.option_form_widget import (
        OptionFormWidget,
    )
    from app.widget.motion import preferences

    c, _, _ = form
    model = FormViewModel(c.options)
    state = model.snapshot()
    widget = OptionFormWidget()
    changes = []
    try:
        widget.build_from_structure(state.structure, state.values)
        widget.bind_fields(lambda key, value: changes.append((key, value)))
        parent = widget.option_items["choice"]
        memo = parent.get_child_widgets_for_value("a")[0].control_widget["memo"]
        widget.show()
        widget.activateWindow()
        assert QTest.qWaitForWindowActive(widget, 1000)
        memo.setFocus(Qt.FocusReason.TabFocusReason)
        assert memo.hasFocus()
        QTest.keyClick(memo, Qt.Key.Key_End)
        QApplication.sendEvent(memo, QInputMethodEvent("zhong", []))
        tip = _BorderlessToolTip("Field help", widget)
        tip.show()
        preferences().set_static(True)
        QApplication.processEvents()
        assert memo.hasFocus()
        assert tip.isVisible() and tip.timer.isActive()
        assert tip.opacityAni.state() == tip.opacityAni.State.Stopped
        assert tip.windowOpacity() == 1
        assert memo.toPlainText() == "old" and not changes
        commit = QInputMethodEvent()
        commit.setCommitString("中")
        QApplication.sendEvent(memo, commit)
        preferences().set_static(False)
        QApplication.processEvents()
        assert memo.hasFocus() and memo.toPlainText() == "old中"
        assert changes == [(field("memo"), "old中")]
    finally:
        widget.close()
        widget.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        preferences().set_static(False)
