from unittest.mock import Mock, patch

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QDialog, QWidget
from qfluentwidgets import MessageBox

from app.desktop.signals import ViewSignalBus
from app.view.main_window.prompts import WindowPrompts
from app.widget.resource_run_confirm_dialog import ResourceRunConfirmDialog


@pytest.fixture
def prompts():
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    runtime = Mock(config_id="A")
    signals = ViewSignalBus()
    display = WindowPrompts(window, runtime, signals, Mock())
    yield display, runtime, signals
    display.shutdown()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)
    app.processEvents()


def test_background_runtime_is_identified_and_titles_stay_current(prompts):
    display, _, signals = prompts
    signals.runtime_message.emit("A", "title", "first")
    signals.runtime_message.emit("B", "title", "second")
    assert display.window.windowTitle() == "first"
    signals.runtime_message.emit("B", "notification", "ok")
    display.tray.notify.assert_called_once_with("[B] ok")
    with patch.object(display, "show_info_bar") as show:
        signals.runtime_message.emit("B", "error", "failed")
        show.assert_called_once_with("error", "[B] failed")
    signals.runtime_message.emit("B", "modal", "one")
    signals.runtime_message.emit("B", "modal", "one")
    signals.runtime_message.emit("A", "modal", "one")
    assert len(display.window.findChildren(MessageBox)) == 2


def test_trust_dialog_deduplicates_and_late_acceptance_cannot_approve_next(prompts):
    display, runtime, _ = prompts
    first = {"config_id": "A", "run_id": "run", "request_id": "1"}
    second = {"config_id": "A", "run_id": "run", "request_id": "2"}
    dismiss = display.confirm(first)
    display.confirm(first)
    assert len(display.window.findChildren(ResourceRunConfirmDialog)) == 1
    old = display.window.findChild(ResourceRunConfirmDialog)
    dismiss()
    display.confirm(second)
    dismiss()
    old.finished.emit(QDialog.DialogCode.Accepted)
    runtime.submit_resource_run_confirmation.assert_not_called()
    active = next(
        d for d in display.window.findChildren(ResourceRunConfirmDialog) if d is not old
    )
    active.finished.emit(QDialog.DialogCode.Accepted)
    active.finished.emit(QDialog.DialogCode.Accepted)
    runtime.submit_resource_run_confirmation.assert_called_once_with(second, True)


def test_shutdown_releases_resource_request_and_blocks_late_prompts(prompts):
    display, runtime, signals = prompts
    identity = {"config_id": "B", "run_id": "run", "request_id": "q"}
    display.confirm(identity)
    display.shutdown()
    display.shutdown()
    runtime.set_confirmation_handler.assert_called_with(None)
    runtime.submit_resource_run_confirmation.assert_called_once_with(identity, False)
    signals.runtime_message.emit("A", "modal", "late")
    assert not display.window.findChildren(MessageBox)


def test_processor_focus_uses_configured_instance_even_when_hidden(editor):
    coordinator, _, _ = editor
    messages = []
    coordinator.view_signals.runtime_message.connect(
        lambda *args: messages.append(args)
    )
    a = coordinator.get_runtime_context("A")
    b = coordinator.get_runtime_context("B")
    b.log_processor._dispatch_display(
        "message", ["toast", "notification", "dialog", "modal"]
    )
    assert messages == [
        ("B", channel, "message")
        for channel in ("toast", "notification", "dialog", "modal")
    ]
    assert not a.logs.entries
