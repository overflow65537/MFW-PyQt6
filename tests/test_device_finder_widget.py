from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QPushButton

from app.view.task_interface.components.elided_combo_box import ElidedComboBox
from app.view.task_interface.components.option_widget_mixin.device_finder_widget import (
    DeviceFinderWidget,
)

LONG_DEVICE_NAME = (
    "MumuPlayer-15.0-0[0](127.0.0.1:16384) 一个非常非常长的设备名称用于测试省略号"
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _make_finder(qapp):
    finder = DeviceFinderWidget()
    finder.combo_box.addItems(["未知设备", LONG_DEVICE_NAME])
    finder.combo_box.setCurrentIndex(1)
    finder.show()
    qapp.processEvents()
    return finder


def test_device_dropdown_adapts_to_row_width_and_elides_long_names(qapp):
    finder = _make_finder(qapp)
    try:
        assert isinstance(finder.combo_box, ElidedComboBox)

        finder.resize(592, 50)
        qapp.processEvents()
        wide_width = finder.combo_box.width()
        assert wide_width > 260
        assert (
            finder.combo_box.geometry().right()
            < finder.search_button.geometry().left()
        )
        assert finder.search_button.geometry().right() == finder.width() - 1
        assert finder.combo_box.text() == LONG_DEVICE_NAME
        assert finder.combo_box.currentText() == LONG_DEVICE_NAME

        finder.resize(240, 50)
        qapp.processEvents()
        assert finder.combo_box.width() < 260
        assert finder.combo_box.width() < wide_width
        assert finder.combo_box.geometry().right() < finder.search_button.x()
        assert finder.search_button.geometry().right() == finder.width() - 1
        displayed = QPushButton.text(finder.combo_box)
        assert displayed != LONG_DEVICE_NAME
        assert "…" in displayed
        assert finder.combo_box.toolTip() == LONG_DEVICE_NAME
    finally:
        finder.close()
        finder.deleteLater()
        qapp.processEvents()
