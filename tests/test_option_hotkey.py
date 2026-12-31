"""Keyboard capture for task hotkeys, including Qt's focus traversal keys."""

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.view.task_interface.components.option_framework.items.hotkey import (
    HotkeyOptionItem,
)


@pytest.fixture
def capture():
    app = QApplication.instance() or QApplication([])
    item = HotkeyOptionItem(
        "keys",
        {
            "hotkeys": [
                {"name": "dash", "default": "E"},
                {"name": "swap", "default": "Q"},
            ]
        },
    )
    changes = []
    item.option_changed.connect(lambda key, values: changes.append((key, dict(values))))
    button = item.control_widget["dash"]
    item.show()
    app.processEvents()
    button._button.click()
    yield button, changes
    item.close()
    item.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize(
    "key, expected",
    [
        (Qt.Key.Key_Shift, "Shift"),
        (Qt.Key.Key_Control, "Ctrl"),
        (Qt.Key.Key_Alt, "Alt"),
        (Qt.Key.Key_Meta, "Meta"),
    ],
)
def test_modifier_is_saved_only_on_release(capture, key, expected):
    button, changes = capture
    QTest.keyPress(button, key)
    assert not changes
    assert button.key() == "E"
    QTest.keyRelease(button, key)
    assert changes == [("keys", {"dash": expected, "swap": "Q"})]
    assert button._button.text() == expected


@pytest.mark.parametrize(
    "key, modifiers, expected",
    [
        (Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier, "Ctrl+A"),
        (Qt.Key.Key_E, Qt.KeyboardModifier.ShiftModifier, "Shift+E"),
        (Qt.Key.Key_F, Qt.KeyboardModifier.AltModifier, "Alt+F"),
        (
            Qt.Key.Key_A,
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
            "Ctrl+Shift+A",
        ),
        (Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier, "Tab"),
        (Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier, "Ctrl+Tab"),
        (Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier, "Shift+Tab"),
    ],
)
def test_capture_once_then_restore_normal_tab_navigation(
    capture, key, modifiers, expected
):
    button, changes = capture
    QTest.keyClick(button, key, modifiers)
    assert changes == [("keys", {"dash": expected, "swap": "Q"})]
    assert button.hasFocus()
    QTest.keyClick(button, Qt.Key.Key_Tab)
    assert not button.hasFocus()
    assert len(changes) == 1


def test_repeat_and_cancel_do_not_commit_pending_modifier(capture):
    button, changes = capture
    QTest.keyPress(button, Qt.Key.Key_Shift)
    for event_type in (QEvent.Type.KeyRelease, QEvent.Type.KeyPress):
        repeat = QKeyEvent(
            event_type, Qt.Key.Key_Shift, Qt.KeyboardModifier.ShiftModifier, "", True
        )
        QApplication.sendEvent(button, repeat)
    QTest.keyClick(button, Qt.Key.Key_Escape)
    assert button._button.text() == "E"
    assert not changes
    button._button.click()
    QTest.keyRelease(button, Qt.Key.Key_Shift)
    QTest.keyClick(button, Qt.Key.Key_B)
    assert changes == [("keys", {"dash": "B", "swap": "Q"})]


def test_losing_focus_cancels_pending_modifier(capture):
    button, changes = capture
    QTest.keyPress(button, Qt.Key.Key_Alt)
    button.clearFocus()
    QTest.keyRelease(button, Qt.Key.Key_Alt)
    assert button._button.text() == "E"
    assert not changes


def test_modifier_only_chord_commits_once_in_press_order(capture):
    button, changes = capture
    QTest.keyPress(button, Qt.Key.Key_Control)
    QTest.keyPress(button, Qt.Key.Key_Shift)
    assert not changes
    QTest.keyRelease(button, Qt.Key.Key_Shift)
    QTest.keyRelease(button, Qt.Key.Key_Control)
    assert changes == [("keys", {"dash": "Ctrl+Shift", "swap": "Q"})]


def test_recaptured_key_is_saved_and_resolves_to_win32_keycode(editor):
    from app.core.utils.pipeline_helper import get_pipeline_override_from_task_option
    from app.presentation.options.form import FormViewModel
    from app.view.task_interface.components.option_framework.option_form_widget import (
        OptionFormWidget,
    )

    coordinator, repo, _ = editor
    spec = coordinator._task_service.interface
    spec["task"][0]["option"] = ["keys"]
    spec["option"]["keys"] = {
        "type": "hotkey",
        "hotkeys": [{"name": "dash", "default": "E"}],
        "pipeline_override": {"Dash": {"key": "{dash.primary}"}},
    }
    assert coordinator.options.select_task(coordinator.tasks.target, "T")
    model = FormViewModel(coordinator.options)
    state = model.snapshot()
    form = OptionFormWidget()
    form.build_from_structure(state.structure, state.values)
    form.bind_fields(lambda field, value: model.edit(state.binding, field, value))
    form.show()
    QApplication.processEvents()
    button = form.option_items["keys"].control_widget["dash"]
    for key, name, code in (
        (Qt.Key.Key_Shift, "Shift", 0x10),
        (Qt.Key.Key_Control, "Ctrl", 0x11),
        (Qt.Key.Key_Alt, "Alt", 0x12),
        (Qt.Key.Key_Tab, "Tab", 0x09),
    ):
        QTest.mouseClick(button._button, Qt.MouseButton.LeftButton)
        QTest.keyClick(button, key)
        saved = next(t for t in repo.get("A").tasks if t.item_id == "T").task_option
        assert saved["keys"]["value"]["dash"] == name
        override = get_pipeline_override_from_task_option(
            spec, saved, controller_type="Win32"
        )
        assert override["Dash"]["key"] == code
    form.close()
    form.deleteLater()
