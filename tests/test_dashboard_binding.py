"""The visible title, actions, cover and changelog share an editor binding."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from app.desktop.contracts import (
    StartResult,
    UpdateKind,
    UpdateOutcome,
    UpdateResult,
    UpdateSource,
    UpdateTarget,
)
from app.presentation.task.run_controls import RunControlsViewModel
from app.utils.release_notes import load_release_notes, save_release_note
from app.view.dashboard_interface import DashboardInterface
from app.view.main_window.pages import DesktopPages


def dispose(page):
    page.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_header_reads_only_the_newest_readable_note(editor, monkeypatch):
    c, _, _ = editor
    save_release_note("project A", "v1.9", "old")
    save_release_note("project A", "v1.10-rc1", "preview")
    save_release_note("project A", "v1.10", "stable")
    corrupt = save_release_note("project A", "v2.0", "")
    assert corrupt is not None
    corrupt.write_bytes(b"\xff")
    reads = []
    read = Path.read_text

    def record(path, **kwargs):
        reads.append(path.stem)
        return read(path, **kwargs)

    monkeypatch.setattr(Path, "read_text", record)
    assert c.interface_api.latest_note() == ("v1.10", "stable")
    assert reads == ["v2.0", "v1.10"]
    assert list(load_release_notes("project A")) == ["v1.10", "v1.10-rc1", "v1.9"]


def test_switch_reloads_title_version_cover_and_release_note(editor, tmp_path):
    c, _, _ = editor
    file = tmp_path / "bundle B/interface.json"
    data = json.loads(file.read_text())
    data.update(
        {"version": "v2.0", "description": "**test**\n[info](https://example.invalid)"}
    )
    file.write_text(json.dumps(data))
    cover = file.parent / "dashboard.png"
    (file.parent / "dashboard.jpg").write_bytes(b"invalid")
    image = QImage(100, 60, QImage.Format.Format_RGB32)
    image.fill(0x143F61)
    assert image.save(str(cover))
    save_release_note("project B", "v2.0", "new notes")
    page = DashboardInterface(c)
    try:
        assert page.title_label.text() == "project A"
        assert not page.model.state.note
        assert c.select_config("B")
        QApplication.processEvents()
        assert page.title_label.text() == "project B"
        assert page.subtitle_label.text() == "test info"
        assert "v2.0" in page.version_label.text()
        page.show()
        QApplication.processEvents()
        assert page._hero_cover_pixmap is not None
        assert page._hero_cover_pixmap.toImage().pixelColor(0, 0).name() == "#143f61"
        assert page.release.version.text() == "v2.0"
        assert "new notes" in page.release.content.text()
        assert c.select_config("A")
        QApplication.processEvents()
        assert "v2.0" not in page.version_label.text()
        assert page.release.content.isHidden()
        assert not page.release.content.text()
    finally:
        dispose(page)


def test_only_current_project_notes_are_reloaded_after_a_check(editor, tmp_path):
    c, _, _ = editor
    page = DashboardInterface(c)
    try:

        def available(key):
            target = UpdateTarget(
                "check",
                UpdateSource.CHECK,
                UpdateKind.PROJECT,
                key,
                key,
                tmp_path / f"bundle {key}",
                f"project {key}",
                "v1.0.0",
            )
            save_release_note(target.project, "v2.0", f"content {key}")
            c.updates.completed.emit(
                UpdateResult(target, UpdateOutcome.AVAILABLE, version="v2.0")
            )

        available("B")
        assert not page.model.state.note
        available("A")
        assert "content A" in page.release.content.text()
    finally:
        dispose(page)


def test_switch_while_click_queued_cannot_retarget_the_home_button(editor):
    c, _, _ = editor
    controls = RunControlsViewModel(c.runtime, c.view_signals)
    controls.bind()
    route = Mock()
    pages = Mock(
        spec=DesktopPages,
        services=c,
        tasks=SimpleNamespace(run_controls=controls),
        routes=SimpleNamespace(on_task_start=route),
    )

    def start(target):
        return DesktopPages.start(pages, target)

    page = DashboardInterface(c, start_task=start)
    requests = []

    async def admit(key, task_id=None, **kwargs):
        requests.append(key)
        return StartResult(key, True)

    async def exercise():
        button = page.action_layout.start_button
        assert button is not None
        with patch.object(c._instances, "start_result", side_effect=admit):
            button.click()
            assert c.select_config("B")
            button.click()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert requests == ["A"]
            route.assert_not_called()
            QApplication.processEvents()
            button.click()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert requests == ["A", "B"]
            route.assert_called_once()
            # The same ID after a round trip belongs to a different editor revision.
            button.click()
            assert c.select_config("A") and c.select_config("B")
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert requests == ["A", "B", "B"]
            route.assert_called_once()
            QApplication.processEvents()
            button.click()
            c.begin_shutdown()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            route.assert_called_once()

    try:
        asyncio.run(exercise())
    finally:
        controls.unbind()
        dispose(page)


def test_shortcut_press_and_child_click_each_dispatch_only_once(editor):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    navigate, start = Mock(), Mock()
    page = DashboardInterface(editor[0], open_task=navigate, start_task=start)
    try:
        page.resize(1100, 700)
        page.show()
        QApplication.processEvents()
        button = page.action_layout.start_button
        assert button is not None
        card = button.parentWidget()
        assert card is not None
        QTest.mouseClick(card, Qt.MouseButton.LeftButton, pos=QPoint(22, 55))
        navigate.assert_called_once_with()
        start.assert_not_called()
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        start.assert_called_once_with(editor[0].tasks.target)
        navigate.assert_called_once_with()
        QTest.mouseClick(card, Qt.MouseButton.RightButton, pos=QPoint(22, 55))
        navigate.assert_called_once_with()
    finally:
        page.close()
        dispose(page)


def test_cover_text_contrast_includes_hover_and_final_composited_gradient(editor):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor

    from app.view.dashboard_interface.surface import LiquidGlassHeroCard, hero_palette
    from app.widget.visual import luminance

    card = LiquidGlassHeroCard()
    try:
        card.resize(920, 210)
        card.show()
        QApplication.processEvents()
        card._glow_pos = QPointF(0.15, 0.46)
        card._hover.to(1, start=1)
        for covers in [
            ("#fefefe", "#fafafa", "#ffffff"),
            ("#060409", "#343634", "#07171f"),
            ("#172627", "#ffefc2", "#FFFFFF"),
            ("#ff0066", "#dcffe1", "#23a2eb"),
            ("#7e7e7e", "#918282", "#808080"),
        ]:
            ink, palette = hero_palette(tuple(map(QColor, covers)))
            left, middle, right = palette
            card.set_palette(left, middle, right, QColor("#999999"))
            image = card.grab().toImage()
            ratio = image.devicePixelRatio()
            text = luminance(ink)
            for x in range(26, 894, 17):
                for y in range(25, 185, 11):
                    bg = luminance(image.pixelColor(round(x * ratio), round(y * ratio)))
                    assert (max(bg, text) + 0.05) / (min(bg, text) + 0.05) >= 4.5
        card.hide()
        assert card._hover.value == 0
    finally:
        dispose(card)
