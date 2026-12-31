"""Exercise the real confirmation button, including failed validation and retry."""

import json
from unittest.mock import Mock, patch

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from qfluentwidgets import TogglePushButton

from app.presentation.task.config_list import ConfigListViewModel
from app.utils.config_share import encode_config_tasks
from app.view.task_interface.components.add_task_message_box import (
    AddConfigDialog,
    AddTaskDialog,
)


@pytest.fixture
def parent():
    app = QApplication.instance() or QApplication([])
    widget = QWidget()
    widget.resize(1100, 800)
    widget.show()
    yield widget
    widget.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def config_dialog(editor, parent):
    c, _, _ = editor
    model = ConfigListViewModel(
        c.configs,
        activate=c.select_config,
        state=c.get_runtime_state,
        add=c.create_config,
        remove=c.delete_config,
    )

    def create():
        dialog = AddConfigDialog(model, parent=parent)
        dialog.show()
        return dialog

    return create


def test_task_keyboard_mouse_and_group_duplicates_share_one_ordered_selection(parent):
    defaults = {"daily": {"option": {"value": "foo"}}, "extra": {}}
    submit = Mock(side_effect=[False, True])
    dialog = AddTaskDialog(
        defaults,
        submit,
        {
            "task": [
                {
                    "name": "daily",
                    "group": ["common", "second"],
                    "default_check": False,
                },
                {"name": "extra", "group": "common"},
            ]
        },
        parent=parent,
    )
    dialog.show()
    accepted = Mock(wraps=dialog.accept)
    with patch.object(dialog, "accept", accepted):
        assert dialog.isVisible()
        dialog.yesButton.click()
        accepted.assert_not_called()
        submit.assert_not_called()
        buttons = dialog.findChildren(TogglePushButton)
        first, second = [b for b in buttons if b.property("taskName") == "daily"]
        extra = next(b for b in buttons if b.property("taskName") == "extra")
        QTest.mouseClick(second, Qt.MouseButton.LeftButton)
        assert first.text() == second.text() == "daily ×1"
        QTest.keyClick(extra, Qt.Key.Key_Space)
        QTest.keyClick(first, Qt.Key.Key_Space)
        QTest.mouseClick(first, Qt.MouseButton.LeftButton)
        QTest.mouseClick(second, Qt.MouseButton.RightButton)
        assert first.text() == second.text() == "daily ×2"
        dialog.yesButton.click()
        accepted.assert_not_called()
        assert dialog.isVisible()
        assert submit.call_count == 1
        dialog.yesButton.click()
        accepted.assert_called_once_with()
        dialog.yesButton.click()
        assert submit.call_count == 2
    tasks = submit.call_args.args[0]
    assert [t.name for t in tasks] == ["daily", "extra", "daily"]
    assert [t.is_checked for t in tasks] == [False, True, False]
    assert len({t.item_id for t in tasks}) == 3
    tasks[0].task_option["option"]["value"] = "changed"
    assert tasks[2].task_option["option"]["value"] == "foo"
    assert defaults["daily"]["option"]["value"] == "foo"


def test_config_labels_need_not_be_unique_and_retry_keeps_input(
    editor, config_dialog, tmp_path
):
    c, _, _ = editor
    for key in "AB":
        assert c._config_service.update_bundle(key, f"bundle {key}", "same")
    path = tmp_path / "bundle B/interface.json"
    data = json.loads(path.read_text(encoding="utf8"))
    data["preset"] = [
        {"name": "first", "label": "same", "task": []},
        {"label": "invalid"},
        {"name": "second", "label": "same", "task": [{"name": "Daily"}]},
    ]
    path.write_text(json.dumps(data), encoding="utf8")
    dialog = config_dialog()
    dialog.resource_combo.setCurrentIndex(1)
    dialog.preset_combo.setCurrentIndex(2)
    assert dialog.resource_combo.currentText() == "same (B)"
    assert dialog.preset_combo.currentText() == "same (second)"
    dialog.name_edit.setText("My config")
    with (
        patch.object(dialog, "accept", wraps=dialog.accept) as accept,
        patch.object(c._config_repo, "save_config", return_value=False) as save,
    ):
        dialog.yesButton.click()
        accept.assert_not_called()
        save.assert_called_once()
        assert dialog.name_edit.text() == "My config"
        assert c.configs.current_config_id == "A"
        assert len(c.configs.list_configs()) == 2
    with patch.object(dialog, "accept", wraps=dialog.accept) as accept:
        dialog.yesButton.click()
        accept.assert_called_once_with()
    current = c.configs.get_current_config()
    assert current.name == "My config" and current.bundle == "B"
    assert [t.name for t in current.tasks if not t.is_base_task()] == ["Daily"]


@pytest.mark.parametrize("change", ["editor", "directory", "preset", "invalid"])
def test_changed_source_cannot_be_used_by_open_dialog(
    change, editor, config_dialog, tmp_path
):
    c, repo, _ = editor
    path = tmp_path / "bundle B/interface.json"
    backup = path.read_text(encoding="utf8")
    data = json.loads(backup)
    data["preset"] = [{"name": "first", "task": []}]
    path.write_text(json.dumps(data), encoding="utf8")
    dialog = config_dialog()
    dialog.resource_combo.setCurrentIndex(1)
    dialog.preset_combo.setCurrentIndex(1)
    if change == "editor":
        assert c.select_config("B") and c.select_config("A")
    elif change == "directory":
        assert c._config_service.update_bundle("B", "bundle A")
    else:
        path.write_text(backup if change == "preset" else "{", encoding="utf8")
    before = repo.main_config_path.read_bytes()
    with patch.object(dialog, "accept") as accept:
        dialog.yesButton.click()
        accept.assert_not_called()
        assert repo.main_config_path.read_bytes() == before
        assert c.configs.current_config_id == "A"


def test_share_is_validated_against_key_and_warns_only_after_success(
    editor, config_dialog
):
    c, _, _ = editor
    dialog = config_dialog()
    dialog.import_switch.setChecked(True)
    payload = encode_config_tasks(
        c.configs.get_config("B"), interface={**c.tasks.interface, "version": "v0.9"}
    )
    with patch.object(dialog, "accept", wraps=dialog.accept) as accept:
        for value in ("", "malformed", payload):
            dialog.import_edit.setPlainText(value)
            dialog.yesButton.click()
            accept.assert_not_called()
            assert dialog.version_mismatch is None
        dialog.resource_combo.setCurrentIndex(1)
        dialog.yesButton.click()
        accept.assert_called_once_with()
    assert dialog.version_mismatch == ("v0.9", "v1.0.0")
    assert c.configs.get_current_config().bundle == "B"
