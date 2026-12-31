"""Bounded rows, icon invalidation, and mouse releases across log eviction."""

from unittest.mock import patch

import pytest
from PySide6.QtCore import QByteArray, QEvent, QEventLoop, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QToolButton

from app.common.config import cfg
from app.view.task_interface.components.logoutput_widget import LogoutputWidget
from app.view.task_interface.components.panel_splitter import LOG_PANEL_MIN_WIDTH


@pytest.fixture
def history(editor, monkeypatch):
    services = editor[0]
    saved = cfg.get
    monkeypatch.setattr(
        cfg, "get", lambda key: 1 if key is cfg.log_max_images else saved(key)
    )
    root = services.interface_api.directory
    image = QImage(8, 8, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    assert image.save(str(root / "red.png"))
    image.fill(QColor("blue"))
    assert image.save(str(root / "blue.png"))
    interface = services._interface_manager.get_interface()
    interface.update(log="red.png", icon="blue.png")
    logs = services.runtime.logs
    logs.append("INFO", "**old**")
    logs.entries[-1].image_bytes = QByteArray((root / "blue.png").read_bytes())
    panel = LogoutputWidget(services)
    yield services, panel, logs
    panel.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def icon_color(button):
    return button.icon().pixmap(8, 8).toImage().pixelColor(4, 4)


def test_wrapped_log_keeps_all_lines_between_task_and_time_after_resize(history):
    _, panel, logs = history
    panel.setMinimumWidth(LOG_PANEL_MIN_WIDTH)
    panel.resize(346, 460)
    panel.show()
    QApplication.processEvents()
    item = panel._log_items[0]
    message = (
        "[Agent 0] 2026-12-31 20:21:51,890 - INFO - 战斗结束: combat_ui_lost (正常)"
    )
    for text in (message, f"**INFO** {message} {message}", "Done"):
        logs.append("INFO", text)
        for width in (346, 640, LOG_PANEL_MIN_WIDTH):
            panel.resize(width, 460)
            # Rich text can post another layout request while the row is reused.
            QApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 100)
            assert panel.width() == width
            assert panel._log_items[0] is item
            assert item._preview_button.isVisible()
            label = item._message_label
            assert label.height() >= label.heightForWidth(label.width()) > 0
            assert item._task_label.geometry().bottom() < label.y()
            assert label.geometry().bottom() < item._time_label.y()


def test_eviction_reuses_only_the_oldest_and_resets_image_style_and_source(history):
    services, panel, logs = history
    original = panel._log_items[-1]
    assert original.data.has_rich_content
    assert len(panel.snapshot_images()) == 1
    context = services.get_runtime_context("A")
    context.current_task = "T"
    with (
        patch.object(services.interface_api, "log_icons", side_effect=AssertionError),
        patch.object(services.tasks, "get_tasks", side_effect=AssertionError),
    ):
        for i in range(10):
            logs.append("WARNING", f"plain {i}")
    assert panel._log_items == [original]
    assert original.data.task_name == "Daily"
    assert original.data.message == "plain 9"
    assert original.level == "WARNING"
    assert not original.data.has_rich_content
    assert not panel.snapshot_images()
    button = original.findChild(QToolButton)
    assert not button.isEnabled()
    assert icon_color(button) == QColor("red")
    services._interface_manager.get_interface()["log"] = "missing.png"
    services.view_signals.config_changed.emit("A")
    logs.append("INFO", "fallback")
    assert icon_color(button) == QColor("blue")
    context.current_task = None
    assert services.select_config("B")
    services.runtime.logs.append("INFO", "B only")
    assert len(panel._log_items) == 1
    assert panel._log_items[0] is not original
    assert panel._log_items[0].data.message == "B only"


@pytest.mark.parametrize("action", ["append", "clear", "switch"])
def test_pressed_thumbnail_cannot_be_reassigned_to_a_new_entry(history, action):
    services, panel, logs = history
    panel.resize(540, 460)
    panel.show()
    QApplication.processEvents()
    original = panel._log_items[-1]
    button = original.findChild(QToolButton)
    assert button.isEnabled()
    QTest.mousePress(button, Qt.MouseButton.LeftButton)
    assert button.isDown()
    with patch.object(QDialog, "exec") as show:
        if action == "switch":
            assert services.select_config("B")
        elif action == "clear":
            panel.clear_log()
        else:
            logs.append("INFO", "other row")
        assert original not in panel._log_items
        QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
        show.assert_not_called()


def test_burst_has_one_highlight_and_archive_mark_is_interruptible(history):
    from app.widget.motion import preferences

    services, panel, logs = history
    panel.resize(540, 460)
    panel.show()
    QTest.qWait(10)
    assert panel._recent.item is None
    archive = panel.generate_log_zip_button
    with patch.object(panel._recent, "to", wraps=panel._recent.to) as pulse:
        for i in range(12):
            logs.append("INFO", f"batched {i}")
        QTest.qWait(20)
        pulse.assert_called_once()
        assert panel._recent.item is panel._log_items[-1]
        assert panel._recent.item.data.message == "batched 11"
    with patch.object(archive.mark, "to", wraps=archive.mark.to) as mark:
        logs.append("ERROR", "failure")
        logs.append("ERROR", "repeated")
        mark.assert_called_once()
        assert archive.mark.value and panel._user_event_filter_installed
        assert not archive.grab().isNull()
    QTest.keyClick(panel, Qt.Key.Key_A)
    assert archive.mark.value == 0 and not panel._user_event_filter_installed
    logs.append("ERROR", "again")
    panel.hide()
    assert not panel._user_event_filter_installed and not panel._recent.pending
    panel.show()
    try:
        preferences().set_static(True)
        logs.append("ERROR", "static")
        assert archive.mark.value > 0 and not panel._recent.pending
        assert archive.mark.state() == archive.mark.State.Stopped
        assert services.select_config("B")
        assert not panel._user_event_filter_installed and archive.mark.value == 0
        assert panel._recent.item is None
    finally:
        preferences().set_static(False)
        panel.hide()
