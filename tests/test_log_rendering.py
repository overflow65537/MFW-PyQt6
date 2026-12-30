"""Bounded rows, icon invalidation, and mouse releases across log eviction."""

from unittest.mock import patch

import pytest
from PySide6.QtCore import QByteArray, QEvent, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QToolButton

from app.common.config import cfg
from app.view.task_interface.components.logoutput_widget import LogoutputWidget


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
