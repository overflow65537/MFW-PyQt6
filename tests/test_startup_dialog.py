"""Startup prompts never request elevation or quit the application themselves."""

import sys
from unittest.mock import Mock, patch

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from app.utils import startup_dialog as ui


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("original", [True, False])
def test_wait_closes_temporary_windows_and_restores_quit_policy_on_error(app, original):
    before = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(original)
    visible = {w for w in app.topLevelWidgets() if w.isVisible()}
    try:
        with pytest.raises(RuntimeError), ui.StartupDialogManager().closing():
            assert not app.quitOnLastWindowClosed()
            assert any(
                isinstance(w, ui.StartupDialog) and w.isVisible()
                for w in app.allWidgets()
            )
            raise RuntimeError
        assert app.quitOnLastWindowClosed() == original
        assert {w for w in app.topLevelWidgets() if w.isVisible()} == visible
    finally:
        app.setQuitOnLastWindowClosed(before)


def test_dialog_selects_an_action_and_keeps_supplied_parent(app):
    parent = QWidget()
    parent.show()
    action = ui.DialogButton("Continue", is_primary=True)
    try:
        with patch.object(ui.StartupDialog, "exec", lambda self: self._choose(action)):
            result = ui.StartupDialogManager(parent).show_custom(
                "Title", "Details", buttons=[action]
            )
        assert result is action and parent.isVisible()
    finally:
        parent.close()


@pytest.mark.parametrize(
    "platform,admin,count",
    [("win32", True, 1), ("win32", False, 2), ("linux", False, 1)],
)
def test_elevation_is_a_windows_non_admin_choice_only(app, platform, admin, count):
    manager = ui.StartupDialogManager()
    manager.show_custom = Mock(side_effect=lambda *a, buttons: buttons[-1])
    with patch.object(sys, "platform", platform):
        assert manager.show_stale_instance_recovery_failed(is_admin=admin) == (
            count == 2
        )
    assert len(manager.show_custom.call_args.kwargs["buttons"]) == count


@pytest.mark.parametrize("fatal", [True, False])
def test_copy_diagnostics_only_when_requested(app, fatal):
    manager = ui.StartupDialogManager()
    error = ValueError("details")
    with patch.object(ui, "QApplication") as gui:
        manager.show_custom = Mock(return_value=None)
        manager.show_exception(ValueError, error, None, fatal=fatal)
        gui.clipboard.assert_not_called()
        manager.show_custom.side_effect = lambda *a, buttons, **kw: buttons[0]
        manager.show_exception(ValueError, error, None, fatal=fatal)
        detail = manager.show_custom.call_args.kwargs["detail"]
        assert "ValueError: details" in detail
        gui.clipboard.return_value.setText.assert_called_once_with(detail)
