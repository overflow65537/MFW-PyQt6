from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QPushButton

from app.common.constants import _CONTROLLER_
from app.desktop import device_discovery
from app.view.task_interface.components.option_widget_mixin.controller_setting_mixin import (
    ControllerSettingWidget,
)
from app.view.task_interface.components.option_widget_mixin.device_finder_widget import (
    DeviceFinderWidget,
)
from app.widget.elided_combo_box import ElidedComboBox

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
            finder.combo_box.geometry().right() < finder.search_button.geometry().left()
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


def test_search_auto_selects_first_device_only_without_a_selection(
    editor, qapp, monkeypatch
):
    c, repo, _ = editor
    c._task_service.interface["controller"].append({"name": "Android", "type": "Adb"})
    assert c.options.select_task(c.tasks.target, _CONTROLLER_)
    assert c.options.update_controller_selection(c.options.binding, "Android")
    before = repo.load_config("A")
    scheduled = []
    monkeypatch.setattr(device_discovery, "_submit", scheduled.append)
    panel = ControllerSettingWidget(c)
    panel.create_settings()
    fields = panel.resource_setting_widgets
    finder = fields["search_combo"]
    combo = finder.combo_box

    def search(devices):
        finder.search_button.click()
        scheduled.pop().deliver(devices)
        qapp.processEvents()

    try:
        assert not scheduled
        search({})
        assert combo.text() == panel.tr("Unknown Device")
        assert combo.count() == 0
        assert repo.load_config("A") == before

        devices = {
            "MuMu": {"address": "127.0.0.1:16384", "adb_path": "adb.exe"},
            "Other": {"address": "127.0.0.1:5555", "adb_path": "other.exe"},
        }
        search(devices)
        assert combo.currentText() == "MuMu"
        assert combo.count() == 2
        assert fields["address"].text() == "127.0.0.1:16384"
        assert fields["adb_path"].text() == "adb.exe"
        saved = next(t for t in repo.get("A").tasks if t.item_id == _CONTROLLER_)
        assert saved.task_option["Android"]["device_name"] == "MuMu"
        assert saved.task_option["Android"]["address"] == "127.0.0.1:16384"

        combo.setCurrentIndex(1)
        search(devices)
        assert combo.currentText() == "Other"
        assert fields["address"].text() == "127.0.0.1:5555"
    finally:
        panel.deleteLater()


def test_reverse_and_empty_results_preserve_current_candidates(
    editor, qapp, monkeypatch
):
    from app.desktop.controller_fields import profile_for

    c, _, _ = editor
    a, b = [{"name": name, "type": "Adb"} for name in ("First", "Second")]
    c._task_service.interface["controller"].extend((a, b))
    api = c.options
    assert api.select_task(c.tasks.target, _CONTROLLER_)
    assert api.update_controller_selection(api.binding, a["name"])
    scheduled = []
    monkeypatch.setattr(device_discovery, "_submit", scheduled.append)
    search = api.device_search()
    widget = DeviceFinderWidget(search)
    widget.bind(api.binding, profile_for(a), "Saved")
    widget.show()
    qapp.processEvents()
    button = widget.search_button
    idle = button.accessibleName()
    now = [100.0]
    button.loading.clock = lambda: now[0]
    selected = []
    widget.selected.connect(lambda name, _: selected.append(name))
    widget.search_button.click()
    assert len(scheduled) == 1
    assert button.accessibleName() != idle
    assert not button.loading.showing
    now[0] += 0.2
    button.loading.refresh()
    assert button.loading.showing and not button.grab().isNull()
    assert api.update_controller_selection(api.binding, b["name"])
    widget.bind(api.binding, profile_for(b), "Previously selected")
    assert button.accessibleName() == idle and button.loading.started is None
    widget.search_button.click()
    assert len(scheduled) == 2
    scheduled[0].deliver({"stale": {}})
    qapp.processEvents()
    assert not widget.search_button.isEnabled()
    assert widget.combo_box.currentText() == "Previously selected"
    scheduled[1].deliver({"new": {"address": "good"}})
    qapp.processEvents()
    assert widget.search_button.isEnabled()
    assert button.loading.started is None and not button.loading.delay.isActive()
    assert list(widget.device_mapping) == ["new"]
    assert not selected
    widget.search_button.click()
    scheduled[2].deliver({})
    qapp.processEvents()
    assert list(widget.device_mapping) == ["new"]
    assert "Previously selected" in widget.combo_box.currentText()
    widget.combo_box.setCurrentIndex(widget.combo_box.findText("new"))
    assert selected == ["new"]
    widget.deleteLater()


def test_adb_in_worker_and_window_enumeration_on_gui_thread(qapp, monkeypatch):
    import threading

    from PySide6.QtCore import QThreadPool

    from app.desktop.contracts import EditorTarget, FormTarget
    from app.desktop.controller_fields import profile_for

    caller = threading.get_ident()
    captured = []

    def fake_discovery(kind, _):
        captured.append((kind, threading.get_ident()))
        return {
            "match": {"window_name": "Game", "class_name": "App"},
            "foreign": {"window_name": "Other", "class_name": "App"},
        }

    monkeypatch.setattr(device_discovery, "discover_devices", fake_discovery)
    for kind in ("Win32", "Gamepad", "MacOS", "Adb"):
        target = FormTarget(EditorTarget("A", 1), "Controller", 1, kind, "r")
        info = {
            "type": kind,
            "name": kind,
            kind.lower(): {
                "window_regex": "^Game",
                "class_regex": "App",
                "title_regex": "^Game",
            },
        }
        results = []
        search = device_discovery.DeviceSearch(
            lambda bound, expected=target: bound == expected
        )
        search.finished.connect(results.append)
        search.start(target, profile_for(info))
        qapp.processEvents()
        assert QThreadPool.globalInstance().waitForDone(3000)
        qapp.processEvents()
        if kind == "Adb":
            assert captured[-1][1] != caller
            assert len(results[0]) == 2
        else:
            assert captured[-1][1] == caller
            assert list(results[0]) == ["match"]
        search.deleteLater()
