"""Verify real handle gestures and preferences without touching the user's file."""

import pytest
from PySide6.QtCore import QEvent, QPoint, QSignalBlocker, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from app.view.task_interface.components import panel_splitter as panel


class LayoutPreferences:
    task_interface_panel_layout = object()

    def __init__(self):
        self.value = ""
        self.writes = []

    def get(self, key):
        assert key is self.task_interface_panel_layout
        return self.value

    def set(self, key, value):
        assert key is self.task_interface_panel_layout
        self.writes.append(value)
        self.value = value


@pytest.fixture
def panels(monkeypatch):
    app = QApplication.instance() or QApplication([])
    config = LayoutPreferences()
    monkeypatch.setattr(panel, "cfg", config)
    created = []

    def make(*, visible=True):
        splitter = panel.TaskInterfacePanelSplitter()
        created.append(splitter)
        for index in range(3):
            widget = QWidget()
            if index == 2:
                widget.setMinimumWidth(panel.LOG_PANEL_MIN_WIDTH)
            splitter.addWidget(widget)
            splitter.setCollapsible(index, index != 1)
            splitter.setStretchFactor(index, int(index == 1))
        splitter.resize(1327, 450)
        if visible:
            splitter.show()
            app.processEvents()
        return splitter

    yield config, make
    for splitter in created:
        splitter.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def drag(splitter, index, offset):
    handle = splitter.handle(index)
    middle = handle.rect().center()
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=middle)
    QTest.mouseMove(handle, middle + QPoint(offset, 0))
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=handle.rect().center())


def test_drag_both_handles_flush_on_hide_restore_and_resize(panels):
    config, make = panels
    splitter = make()
    splitter.apply_default_layout()
    initial = splitter.sizes()
    assert max(initial) - min(initial) <= 1
    drag(splitter, 1, -65)
    drag(splitter, 2, 45)
    widths = splitter.sizes()
    assert widths[0] < initial[0] and widths[2] < initial[2]
    assert widths[1] > initial[1]
    assert config.writes == []
    splitter.save_layout_to_config()
    assert len(config.writes) == 1
    reopened = make()
    assert reopened.restore_layout_from_config()
    assert reopened.sizes() == widths
    reopened.resize(reopened.width() + 270, 450)
    assert reopened.sizes() == [widths[0], widths[1] + 270, widths[2]]
    reopened.save_layout_to_config()
    assert len(config.writes) == 1


def test_drag_debounced_and_reset_supersedes_unsaved_gesture(panels):
    config, make = panels
    splitter = make()
    splitter.apply_default_layout()
    drag(splitter, 1, -50)
    drag(splitter, 1, -50)
    QTest.qWait(430)
    assert len(config.writes) == 1
    drag(splitter, 2, 48)
    splitter.reset_saved_layout()
    QTest.qWait(430)
    assert len(config.writes) == 2
    assert config.value == ""
    assert max(splitter.sizes()) - min(splitter.sizes()) <= 1
    splitter.save_layout_to_config()
    assert config.value == ""


@pytest.mark.parametrize(
    "value",
    ["", "0,0,0", "3,-1,2", "0,1", "x,y,z", "NaN,1,1", "1,inf,2", "1e308,1e308,1", 123],
)
def test_invalid_saved_layout_falls_back_without_writing(panels, value):
    config, make = panels
    config.value = value
    splitter = make()
    assert not splitter.restore_layout_from_config()
    splitter.apply_default_layout()
    splitter.save_layout_to_config()
    assert config.writes == []


def test_restore_before_show_respects_collapsed_side_and_existing_signal_block(panels):
    config, make = panels
    config.value = "0,2,1"
    splitter = make(visible=False)
    with QSignalBlocker(splitter):
        assert splitter.restore_layout_from_config()
        splitter.show()
        QApplication.processEvents()
        assert splitter.signalsBlocked()
    task, options, logs = splitter.sizes()
    assert task == 0
    assert abs(options - logs * 2) <= 2
    assert not config.writes


def test_prioritize_middle_column_and_readable_logs(panels):
    config, make = panels
    config.value = "7,1,2"
    splitter = make()
    assert splitter.restore_layout_from_config()
    task, options, logs = splitter.sizes()
    assert options >= sum(splitter.sizes()) // 3
    assert logs >= panel.LOG_PANEL_MIN_WIDTH
    assert 0 < task <= sum(splitter.sizes()) * 2 // 3


def test_task_page_keeps_preview_in_sync_and_flushes_only_gestures(panels, editor):
    from app.common.signal_bus import signalBus
    from app.view.monitor.preview_feed import PreviewFeed
    from app.view.task_interface.task_interface_logic import TaskInterface

    config, _ = panels
    feed = PreviewFeed()
    page = TaskInterface(editor[0], preview_feed=feed)
    page.resize(1430, 750)
    try:
        page.show()
        QTest.qWait(40)
        splitter = page.main_splitter
        logs = page.log_output_widget
        before = logs.monitor_card.width()
        drag(splitter, 2, 60)
        QApplication.processEvents()
        resized = logs.monitor_card.width()
        assert resized < before
        assert resized == logs.width() - panel.PANEL_SPLITTER_GUTTER
        assert logs.monitor_card.height() == int(resized * 9 / 16)
        page.hide()
        assert len(config.writes) == 1
        page.show()
        QTest.qWait(40)
        assert logs.monitor_card.width() == resized
        signalBus.task_interface_layout_reset_requested.emit()
        QApplication.processEvents()
        assert logs.monitor_card.width() == before
        page.hide()
        assert config.writes[-1] == ""
        assert len(config.writes) == 2
    finally:
        page.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
