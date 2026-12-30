import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Signal
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QWidget

from app.common.config import cfg
from app.desktop.announcements import read_announcement
from app.desktop.signals import RuntimeSignals, ViewSignalBus
from app.view.main_window.announcements import Announcements
from app.view.main_window.tutorial import Tutorial
from app.widget.notice_message import DelayedCloseNoticeMessageBox


def test_legacy_welcome_and_markdown_only_records(tmp_path):
    first = read_announcement(tmp_path, "Welcome", "old")
    assert first.changed("")
    assert not first.changed(json.dumps({"welcomeMd5": first.welcome_md5}))
    assert read_announcement(tmp_path, "Welcome", "new").changed(first.record())
    directory = tmp_path / "resource/announcement"
    directory.mkdir(parents=True)
    (directory / "02.md").write_text("second", encoding="utf8")
    (directory / "01.md").write_text("## First\nbody", encoding="utf8")
    bulletin = read_announcement(tmp_path, "Welcome", "")
    assert [title for title, _ in bulletin.sections] == ["First", "02"]
    assert not bulletin.changed(bulletin.record())
    assert bulletin.changed("broken")
    (directory / "02.md").write_text("changed", encoding="utf8")
    assert read_announcement(tmp_path, "Welcome", "").changed(bulletin.record())


class Routes(QObject):
    visited = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.target = QWidget(window)
        self.target.setGeometry(10, 12, 400, 160)
        self.active = "home"
        self.visits = []

    def is_current(self, page):
        return self.active == page

    def open(self, page):
        self.active = page

    def tutorial_anchor(self, page, key):
        self.visits.append((page, key))
        return self.target


@pytest.fixture
def shell(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window.resize(1200, 800)
    routes = Routes(window)
    window.show()
    app.processEvents()
    state = {
        cfg.special_task_tutorial_shown: False,
        cfg.announcement: "",
        cfg.multi_resource_adaptation: False,
    }
    getter = cfg.get

    def read(key):
        return state[key] if key in state else getter(key)

    monkeypatch.setattr(cfg, "get", read)
    monkeypatch.setattr(cfg, "set", state.__setitem__)
    runtime = SimpleNamespace(events=RuntimeSignals())
    signals = ViewSignalBus()
    tutorial = Tutorial(window, routes, runtime, signals)
    ui = SimpleNamespace(
        window=window,
        routes=routes,
        state=state,
        runtime=runtime,
        signals=signals,
        tutorial=tutorial,
    )
    yield ui
    tutorial.shutdown()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)
    app.processEvents()


def test_announcement_first_then_six_steps_and_replay(shell):
    ui = shell
    page = SimpleNamespace(data={"welcome": "first", "version": "v1.0.0"})
    bulletins = Announcements(ui.window, page)
    tutorial = ui.tutorial
    bulletins.ready.connect(tutorial.start)
    bulletins.initial()
    dialog = bulletins.dialog
    assert isinstance(dialog, DelayedCloseNoticeMessageBox)
    assert not dialog.button_cancel.isEnabled()
    assert ui.routes.active == "home"
    page.data["welcome"] = "updated during dialog"
    dialog._enable_close()
    ready = QSignalSpy(bulletins.ready)
    dialog.button_cancel.click()
    assert ready.count() or ready.wait(2000)
    assert ui.routes.active == "task"
    assert read_announcement(Path.cwd(), "Welcome", "updated during dialog").changed(
        ui.state[cfg.announcement]
    )
    for _ in range(6):
        tutorial._timer.stop()
        tutorial._present()
        assert tutorial.overlay
        tutorial.overlay.close()
    assert ui.routes.visits == [
        ("task", "main"),
        ("task", "config"),
        ("task", "tasks"),
        ("task", "archive"),
        ("monitor", "main"),
        ("schedule", "main"),
    ]
    assert ui.state[cfg.special_task_tutorial_shown]
    assert ui.routes.active == "task"
    tutorial.start()
    assert not tutorial._timer.isActive()
    tutorial.replay()
    assert tutorial._timer.isActive()
    bulletins.shutdown()


def test_suppression_and_multi_resource_disable_do_not_mark_read(shell):
    page = SimpleNamespace(data={"welcome": "first"})
    controller = Announcements(shell.window, page)
    calls = []
    controller.ready.connect(lambda: calls.append(True))
    with patch(
        "app.view.main_window.announcements.is_welcome_announcement_auto_show_permitted",
        return_value=False,
    ):
        controller.initial()
    assert controller.dialog is None and calls == [True]
    controller.show()
    assert controller.dialog
    controller.disable()
    controller.show()
    assert controller.dialog is None and not shell.state[cfg.announcement]
    controller.shutdown()


def test_controller_hint_late_timer_and_queued_slot_cannot_cross_aba(shell):
    ui = shell
    a = ui.runtime.events
    old = ui.tutorial.hints
    a.controller_setup_hint_requested.emit({"controller_name": "A"})
    assert ui.tutorial._hint_timer.isActive()
    ui.runtime.events = RuntimeSignals()
    ui.signals.active_runtime_changed.emit("B")
    assert not ui.tutorial._hint_timer.isActive()
    ui.runtime.events = a
    ui.signals.active_runtime_changed.emit("A")
    old.received({"controller_name": "Old A"})
    assert not ui.tutorial._hint_timer.isActive()
    a.controller_setup_hint_requested.emit({"controller_name": "new"})
    ui.tutorial._hint_timer.stop()
    ui.tutorial._show_hint()
    overlay = ui.tutorial.hint_overlay
    assert overlay is not None
    ui.window.resize(1300, 900)
    QApplication.processEvents()
    assert overlay.size() == ui.window.size()
    ui.signals.active_runtime_changed.emit("B")
    assert not ui.tutorial.hint_overlay


def test_first_visit_when_no_targets_did_not_mark_complete(shell):
    tutorial = shell.tutorial
    shell.routes.target.hide()
    tutorial.start()
    for _ in range(6):
        tutorial._timer.stop()
        tutorial._present()
    assert not shell.state[cfg.special_task_tutorial_shown]
    shell.routes.target.show()
    shell.routes.open("task")
    shell.routes.visited.emit()
    assert tutorial._timer.isActive()
