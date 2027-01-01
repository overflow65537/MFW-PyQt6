"""Bounded rows, icon invalidation, and mouse releases across log eviction."""

import asyncio
from threading import Event, get_ident
from time import monotonic
from unittest.mock import Mock, patch

import pytest
from PIL import Image
from PySide6.QtCore import QEvent, QEventLoop, Qt, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QToolButton

from app.common.config import cfg
from app.desktop import runtime_logs
from app.presentation.task.logs import RuntimeLogBinding
from app.view.task_interface.components.log_format import display_level, format_message
from app.view.task_interface.components.log_item_widget import LOG_ROW_HEIGHT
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
    context = services.get_runtime_context("A")
    context.current_task = "T"
    context.current_task_name = "Daily"
    context.monitor.update_frame(Image.new("RGB", (8, 8), "blue"))
    logs = services.runtime.logs
    logs.append("INFO", "**old**")
    context.monitor.clear_frame()
    panel = LogoutputWidget(services)
    yield services, panel, logs
    panel.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def icon_color(button):
    image = button.icon().pixmap(8, 8).toImage()
    return image.pixelColor(image.rect().center())


def _wait_until(ready):
    deadline = monotonic() + 3
    while not ready():
        assert monotonic() < deadline
        loop = QEventLoop()
        QTimer.singleShot(5, loop.quit)
        loop.exec()


def test_replay_reserves_only_full_visible_cards_and_keeps_history(editor, monkeypatch):
    services = editor[0]
    saved = cfg.get
    monkeypatch.setattr(
        cfg, "get", lambda key: 25 if key is cfg.log_max_images else saved(key)
    )
    context = services.get_runtime_context("B")
    context.current_task = "T"
    context.monitor.update_frame(Image.new("RGB", (8, 8), "blue"))
    for i in range(25):
        context.logs.append("INFO", str(i))
    panel = LogoutputWidget(services)
    try:
        panel.resize(360, 472)
        panel.show()
        QApplication.processEvents()
        assert services.select_config("B")
        panel._replay_timer.stop()
        skeleton = panel._placeholders
        assert not skeleton.loading.showing
        skeleton.loading.begin(monotonic() - 1)
        QApplication.processEvents()
        assert skeleton.loading.showing
        assert 4 <= skeleton.rows <= 5
        assert skeleton.height() <= panel.log_scroll_area.viewport().height()
        assert skeleton.height() >= skeleton.rows * LOG_ROW_HEIGHT
        assert not skeleton.grab().isNull()
        panel.resize(360, 272)
        QApplication.processEvents()
        assert 1 <= skeleton.rows <= 3
        context.logs.append("INFO", "25")
        panel._replay_timer.start(0)
        _wait_until(lambda: not panel._pending_rows)
        assert not skeleton.isVisible()
        assert [r.data.message for r in panel._log_items] == [
            str(i) for i in range(1, 26)
        ]
        assert all(r.height() >= LOG_ROW_HEIGHT for r in panel._log_items)
        assert len(context.logs.snapshot_images()) == 25
        assert len(context.logs.entries) == 26
    finally:
        panel.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_late_thumbnail_and_pending_rows_do_not_cross_configs(editor, monkeypatch):
    from app.view.task_interface.components import log_item_widget as images

    services = editor[0]
    context = services.get_runtime_context("A")
    context.current_task = "T"
    context.monitor.update_frame(Image.new("RGB", (320, 180), "blue"))
    for i in range(25):
        context.logs.append("INFO", str(i))
    started, release = Event(), Event()
    worker = []
    decode = images._thumbnail

    def delayed(png):
        worker.append(get_ident())
        started.set()
        release.wait(3)
        return decode(png)

    monkeypatch.setattr(images, "_thumbnail", delayed)
    panel = LogoutputWidget(services)
    try:
        _wait_until(started.is_set)
        assert worker[0] != get_ident()
        assert panel._log_items[-1].data.message == "24"
        assert services.select_config("B")
        services.runtime.logs.append("INFO", "new")
        release.set()
        _wait_until(lambda: panel._thumbnails._active is None)
        assert not panel._pending_rows and not panel._placeholders.rows
        assert [r.data.message for r in panel._log_items] == ["new"]
        assert panel._log_items[0].data.thumbnail is None
        assert services.select_config("A")
        _wait_until(
            lambda: (
                len(panel._log_items) == 25
                and all(row.data.thumbnail is not None for row in panel._log_items)
            )
        )
        assert icon_color(panel._log_items[-1]._preview_button) == QColor("blue")
    finally:
        release.set()
        panel.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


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
    assert len(logs.snapshot_images()) == 1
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
    assert not logs.snapshot_images()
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
        assert panel._log_items[-1].data.message == "batched 11"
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


@pytest.mark.parametrize(
    "level,text,expected",
    [
        ("DEBUG", "details", "INFO"),
        ("DEBUG", " failure!! ", "ERROR"),
        ("WARNING", "failed during processing", "WARNING"),
        ("INFO", "错误 42", "INFO"),
        ("INFO", "xerror", "INFO"),
        ("INFO", "FAILED!", "ERROR"),
        ("WARNING", " 失敗。", "ERROR"),
        ("INFO", "錯誤", "ERROR"),
        ("CRITICAL", "error", "CRITICAL"),
    ],
)
def test_display_levels_respect_keyword_boundaries(level, text, expected):
    assert display_level(level, text) == expected


def test_rich_and_plain_log_messages():
    assert format_message("x & y < 5", "black") == ("x & y < 5", False)
    assert format_message("x & y\n< 5", "black") == ("x &amp; y<br>&lt; 5", True)
    for text, expected in (
        ("**done**", "<strong>done</strong>"),
        ("<b>done</b>", "<b>done</b>"),
        ("[color:#345678]go[/color]", "color: #345678;"),
        ('[color:red";]go[/color]', "color: black;"),
    ):
        rendered, rich = format_message(text, "black")
        assert rich and expected in rendered


def test_two_panels_are_read_only_and_share_the_same_archive_window(editor):
    services, _, _ = editor
    context = services.get_runtime_context("A")
    logs = context.logs
    context.current_task = "T"
    context.current_task_name = "Daily"
    context.monitor.update_frame(Image.new("RGB", (8, 8), "blue"))
    old_limit = cfg.get(cfg.log_max_images)
    panels = []
    try:
        cfg.set(cfg.log_max_images, 3, save=False)
        with patch("app.desktop.runtime_logs.logger") as logger:
            logs.append("DEBUG", "**first**")
            original = logs.entries[0]
            for _ in range(2):
                panels.append(LogoutputWidget(services))
            for text in ("second", "third"):
                logs.append("INFO", text)
            logger.info.assert_called_with("[%s] %s", "INFO", "third")
            assert logger.info.call_count == 2
            assert original.level == "DEBUG" and original.text == "**first**"
            for panel in panels:
                rows = panel._log_items
                assert rows[0].level == "INFO"
                assert rows[0].data.thumbnail is rows[-1].data.thumbnail
                assert rows[0].data.thumbnail is not None
            cfg.set(cfg.log_max_images, 1, save=False)
            assert all(len(panel._log_items) == 1 for panel in panels)
            assert len(logs.snapshot_images()) == 1
            context.monitor.update_frame(Image.new("RGB", (8, 8), "red"))
            cfg.set(cfg.log_max_images, 3, save=False)
            assert [image.index for image in logs.snapshot_images()] == [2]
            assert services.select_config("B")
            assert services.select_config("A")
            for panel in panels:
                rows = panel._log_items
                assert len(rows) == 3
                assert rows[0].data.image_bytes is rows[1].data.image_bytes is None
                assert rows[2].data.image_bytes is original.image_bytes
                assert icon_color(rows[2]._preview_button) == QColor("blue")
            assert logger.info.call_count == 2
    finally:
        for panel in panels:
            panel.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        cfg.set(cfg.log_max_images, old_limit, save=False)


def test_only_active_task_panel_subscriptions_mirror_to_gui_log(editor):
    services = editor[0]
    logs = services.runtime.logs
    debug = RuntimeLogBinding(services.runtime, services.view_signals)
    observed = Mock()
    debug.added.connect(observed)
    debug.bind()
    with patch.object(runtime_logs, "logger") as logger:
        logs.append("INFO", "debug only")
        observed.assert_called_once()
        panel = LogoutputWidget(services)
        assert panel._log_items[0].data.message == "debug only"
        logger.info.assert_not_called()
        logs.append("WARNING", "live")
        logger.info.assert_called_once_with("[%s] %s", "WARNING", "live")
        assert services.select_config("B")
        logs.append("INFO", "background")
        assert services.select_config("A")
        assert panel._log_items[-1].data.message == "background"
        panel.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        logs.append("INFO", "panel destroyed")
        assert logger.info.call_count == 1


def test_byte_budget_releases_all_shared_rows_and_pressed_thumbnail(
    editor, monkeypatch
):
    services = editor[0]
    context = services.get_runtime_context("A")
    context.current_task = "T"
    logs = context.logs
    red, green, blue = (
        Image.new("RGB", (16, 8), value) for value in ("red", "lime", "blue")
    )
    sizes = [len(runtime_logs._encode_png(image)) for image in (red, green, blue)]
    limit = sizes[1] + max(sizes[0], sizes[2])
    monkeypatch.setattr(runtime_logs, "MAX_LOG_IMAGE_BYTES", limit)
    panels = [LogoutputWidget(services), LogoutputWidget(services)]
    try:
        context.monitor.update_frame(red)
        logs.append("INFO", "red")
        logs.append("INFO", "red again")
        context.monitor.update_frame(green)
        logs.append("INFO", "green")
        previous = logs.snapshot_images()
        assert len(previous) == 3
        assert previous[0].pixels is previous[1].pixels
        assert previous[2].pixels != previous[0].pixels
        for panel in panels:
            panel._log_items[0]._preview_button.setDown(True)
        context.monitor.update_frame(blue)
        logs.append("INFO", "blue")
        assert [item.index for item in logs.snapshot_images()] == [2, 3]
        assert previous[0].pixels == runtime_logs._encode_png(red)
        for panel in panels:
            assert len(panel._log_items) == 4
            for item in panel._log_items[:2]:
                assert item.data.thumbnail is item.data.image_bytes is None
                assert not item._preview_button.isDown()
                assert not item._preview_button.isEnabled()
            assert panel._log_items[-1]._preview_button.isEnabled()
    finally:
        for panel in panels:
            panel.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_slow_image_updates_only_matching_rows_after_rebind(editor):
    services = editor[0]
    context = services.get_runtime_context("A")
    context.current_task = "T"
    logs = context.logs
    panels = [LogoutputWidget(services), LogoutputWidget(services)]
    release = Event()
    encode = runtime_logs._encode_png

    def slow(frame):
        assert release.wait(3)
        return encode(frame)

    async def exercise():
        try:
            context.monitor.update_frame(Image.new("RGB", (8, 8), "blue"))
            logs.append("INFO", "first")
            logs.append("INFO", "second")
            assert services.select_config("B")
            services.runtime.logs.append("INFO", "other configuration")
            assert services.select_config("A")
            context.current_task = None
            logs.append("INFO", "no image")
            rows = [list(panel._log_items) for panel in panels]
            for group in rows:
                assert [row.data.message for row in group] == [
                    "first",
                    "second",
                    "no image",
                ]
                assert all(not row._preview_button.isEnabled() for row in group)
        finally:
            release.set()
        async with asyncio.timeout(3):
            while logs.entries[0].pending_image:
                await asyncio.sleep(0.005)
        for panel, group in zip(panels, rows, strict=True):
            assert panel._log_items == group
            assert group[0].data.thumbnail is group[1].data.thumbnail
            assert icon_color(group[0]._preview_button) == QColor("blue")
            assert group[1]._preview_button.isEnabled()
            assert not group[2]._preview_button.isEnabled()
            assert all(item.data.pending_image is None for item in group)

    try:
        with patch.object(runtime_logs, "_encode_png", side_effect=slow):
            asyncio.run(exercise())
    finally:
        for panel in panels:
            panel.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
