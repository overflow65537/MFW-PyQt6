"""Check the composited panel pixels without reading the desktop or user wallpaper."""

from unittest.mock import patch

import pytest
from PySide6.QtCore import QEvent, QPoint
from PySide6.QtGui import QColor, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from app.view.main_window import appearance
from app.widget import visual
from app.widget.motion import preferences


def _fill(widget, color):
    palette = widget.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor(color))
    widget.setPalette(palette)
    widget.setAutoFillBackground(True)


@pytest.fixture(params=[True, False], ids=["dark", "light"])
def scene(request, monkeypatch):
    app = QApplication.instance() or QApplication([])
    dark = request.param
    monkeypatch.setattr(visual, "isDarkTheme", lambda: dark)
    monkeypatch.setattr(appearance, "isDarkTheme", lambda: dark)
    monkeypatch.setattr(preferences(), "high_contrast", False)
    window = QWidget()
    window.resize(400, 200)
    _fill(window, "#262626" if dark else "#f6f8fb")
    with patch.object(appearance, "cfg") as config:
        config.get.side_effect = {
            config.blurRadius: 15,
            config.background_image_path: "",
            config.background_image_opacity: 100,
        }.get
        background = appearance.WindowBackground(window)
    panel = visual.PanelCard(window)
    panel.setGeometry(40, 40, 320, 120)
    window.show()
    app.processEvents()
    try:
        yield window, background, panel, dark
    finally:
        window.close()
        window.deleteLater()
        app.sendPostedEvents(window, QEvent.Type.DeferredDelete)


def _pixel(frame, x, y):
    return frame.pixelColor(QPoint(x, y) * frame.devicePixelRatio())


def _stripes(window, background, path):
    image = QPixmap(window.size())
    image.fill(QColor("black"))
    with QPainter(image) as painter:
        for x in range(0, image.width(), 12):
            painter.fillRect(x, 0, 6, image.height(), QColor("white"))
    assert image.save(str(path))
    background.load(path)


def _spread(frame, x, y):
    samples = [_pixel(frame, x + i, y).red() for i in range(24)]
    return max(samples) - min(samples)


def test_window_tint_passes_through_and_high_contrast_stays_solid(scene, monkeypatch):
    window, background, panel, dark = scene
    geometry = panel.geometry()
    for color in ("#143532", "#351432") if dark else ("#d1f5fa", "#f5d1fa"):
        _fill(window, color)
        pixel = _pixel(window.grab().toImage(), 200, 100)
        assert abs(pixel.red() - pixel.green()) >= (24 if dark else 12)
        assert (pixel.red() > pixel.green()) == (
            QColor(color).red() > QColor(color).green()
        )
    assert background.opacity._surface.isNull()
    monkeypatch.setattr(preferences(), "high_contrast", True)
    palette = panel.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#284568"))
    panel.setPalette(palette)
    _fill(window, "#fcfcfc")
    assert _pixel(window.grab().toImage(), 200, 100) == panel.palette().window().color()
    assert panel.geometry() == geometry


def test_fine_wallpaper_pattern_survives_center_crop_without_aliasing(scene, tmp_path):
    window, background, _, _ = scene
    image = QPixmap(800, 200)
    image.fill(QColor("red"))
    with QPainter(image) as painter:
        painter.fillRect(200, 0, 400, 200, QColor("black"))
        # Same density, different phase in each quarter of the visible crop.
        for phase in range(4):
            for x in range(0, 100, 4):
                painter.fillRect(
                    200 + phase * 100 + x + phase, 0, 1, 200, QColor("white")
                )
    path = tmp_path / "pattern@2x.png"
    assert image.save(str(path))
    background.load(path)
    frame = window.grab().toImage()
    assert _spread(frame, 40, 20) >= 30
    stripe = [_pixel(frame, x, 100).red() for x in (65, 150, 250, 335)]
    assert max(stripe) - min(stripe) <= 2


def test_only_wallpaper_under_visible_panel_is_blurred(scene, tmp_path):
    window, background, panel, _ = scene
    _stripes(window, background, tmp_path / "pattern.png")
    marker = QWidget(panel)
    marker.setGeometry(100, 30, 2, 40)
    _fill(marker, "#ff0088")
    marker.show()
    frame = window.grab().toImage()
    assert _spread(frame, 60, 90) <= 2
    assert _spread(frame, 60, 20) >= 30
    assert _pixel(frame, 141, 90) == QColor("#ff0088")
    texture = background.opacity._surface.cacheKey()
    panel.move(120, 40)
    frame = window.grab().toImage()
    assert _spread(frame, 60, 90) >= 30
    assert _spread(frame, 160, 90) <= 2
    background.set_opacity(50)
    window.grab()
    assert background.opacity._surface.cacheKey() == texture
    background.set_opacity(100)
    background.opacity.set_radius(0)
    assert _spread(window.grab().toImage(), 160, 90) >= 10
    assert background.opacity._surface.cacheKey() != texture
    background.load("")
    assert background.opacity._surface.isNull() and background.opacity._blurred is None


def test_backdrop_tracks_theme_resize_and_accessibility(scene, tmp_path, monkeypatch):
    window, background, _, dark = scene
    _stripes(window, background, tmp_path / "pattern.png")
    effect = background.opacity
    background.set_opacity(0)
    window.grab()
    assert effect._blurred is None
    background.set_opacity(100)
    first = _pixel(window.grab().toImage(), 200, 100)
    blurred = effect._blurred
    monkeypatch.setattr(visual, "isDarkTheme", lambda: not dark)
    monkeypatch.setattr(appearance, "isDarkTheme", lambda: not dark)
    background._refresh_shade()
    second = _pixel(window.grab().toImage(), 200, 100)
    assert abs(first.red() - second.red()) > 150
    assert effect._blurred is blurred
    window.resize(420, 210)
    background.resize()
    window.grab()
    assert effect._blurred is not blurred
    monkeypatch.setattr(preferences(), "high_contrast", True)
    background._refresh_shade()
    background.opacity.set_radius(8)
    window.grab()
    assert effect._blurred is None


def test_fluent_card_mask_follows_viewport_and_page_visibility(scene, tmp_path):
    window, background, panel, _ = scene
    panel.hide()
    page = QWidget(window)
    page.setGeometry(40, 40, 200, 120)
    card = QWidget(page)
    card.setGeometry(0, -60, 200, 120)
    visual.PanelGroup(page, {card: 6})
    page.show()
    _stripes(window, background, tmp_path / "pattern.png")
    frame = window.grab().toImage()
    assert _spread(frame, 80, 20) >= 30
    assert _spread(frame, 80, 70) <= 2
    card.move(0, 60)
    frame = window.grab().toImage()
    assert _spread(frame, 80, 70) >= 30
    assert _spread(frame, 80, 130) <= 2
    assert _spread(frame, 80, 180) >= 30
    page.hide()
    assert _spread(window.grab().toImage(), 80, 130) >= 30
    assert not visual.visible_panels(window)


def test_new_log_text_stays_readable_on_extreme_background(
    scene, tmp_path, monkeypatch
):
    from app.view.task_interface.components import log_item_widget as logs

    window, background, panel, dark = scene
    extreme = QColor("white" if dark else "black")
    monkeypatch.setattr(logs, "accent", lambda: extreme)
    item = logs.LogItemWidget(
        logs.LogItemData("ERROR", "", "Failed", False, "10:30"), parent=panel
    )
    item.setGeometry(4, 4, 312, 100)
    item.show()
    item.highlight(1)
    image = QPixmap(50, 50)
    image.fill(extreme)
    path = tmp_path / "extreme.png"
    assert image.save(str(path))
    background.load(path)
    assert list(visual.visible_panels(window)) == [panel]
    for opacity in (0, 10, 50, 100):
        background.set_opacity(opacity)
        frame = window.grab().toImage()
        for y in (60, 124):
            base = visual.luminance(_pixel(frame, 325, y))
            for role in (visual.TEXT, visual.CAPTION, visual.WARNING, visual.ERROR):
                low, high = sorted((base, visual.luminance(visual.color(role))))
                assert (high + 0.05) / (low + 0.05) >= 4.5, (opacity, y, role)
