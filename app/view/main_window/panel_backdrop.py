"""Window-aligned frosted wallpaper. Native Mica stays with the compositor."""

from functools import lru_cache
from math import sqrt

import shiboken6
from PySide6.QtCore import QPoint, QRectF, QSize, Qt, Slot
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QGraphicsOpacityEffect

from app.widget.motion import preferences
from app.widget.visual import visible_panels


def _blur(wallpaper, radius):
    """Filter the centered cover once, never the widget tree or desktop."""
    from PIL import Image, ImageFilter

    # A small texture is sufficient at normal blur radii. Filter premultiplied
    # channels so transparent pixels cannot leak their RGB into the edges.
    step = min(4, max(1, radius // 2))
    size = QSize(max(1, wallpaper.width() // step), max(1, wallpaper.height() // step))
    image = wallpaper.pixmap().toImage()
    crop = wallpaper.rect()
    crop.moveCenter(image.rect().center())
    if crop != image.rect():
        image = image.copy(crop)
    # Average the entire sample area. Bilinear drawing can skip narrow lines
    # completely, making a patterned wallpaper flicker during a resize.
    image = image.scaled(
        size,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    image = image.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
    rgba = Image.frombytes("RGBa", size.toTuple(), bytes(image.constBits()))
    if radius:
        rgba = rgba.filter(ImageFilter.GaussianBlur(radius / step))
    return rgba.convert("RGBA")


@lru_cache(maxsize=2)
def _tone_filter(dark):
    """Compress bright patches in dark mode and deep shadows in light mode."""
    from PIL.ImageFilter import Color3DLUT

    # Keep hues instead of laying the same grey veil over every pixel. The
    # headroom includes the translucent card, selected row and hover layers.
    neutral = 0 if dark else 1
    limit = (36 if dark else 33) / 255

    def tint(red, green, blue):
        r, g, b = red - neutral, green - neutral, blue - neutral
        power = 0.2126 * r * r + 0.7152 * g * g + 0.0722 * b * b
        gain = 1 / sqrt(1 + power / (limit * limit))
        return neutral + r * gain, neutral + g * gain, neutral + b * gain

    return Color3DLUT.generate(17, tint)


def _panel_path(window):
    """Use live coordinates, including viewport clips after scrolling."""
    panels = QPainterPath()
    panels.setFillRule(Qt.FillRule.WindingFill)
    for panel, radius in visible_panels(window).items():
        if (
            not shiboken6.isValid(panel)
            or not panel.isVisible()
            or panel.window() is not window
        ):
            continue
        visible = panel.visibleRegion()
        if visible.isEmpty():
            continue
        rect = QRectF(panel.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        shape = QPainterPath()
        shape.addRoundedRect(rect, radius, radius)
        if visible.boundingRect() != panel.rect():
            clip = QPainterPath()
            clip.addRegion(visible)
            shape = shape.intersected(clip)
        panels.addPath(shape.translated(panel.mapTo(window, QPoint())))
    return panels


class WallpaperEffect(QGraphicsOpacityEffect):
    """Replace just the wallpaper under cards, applying the user's opacity once."""

    def __init__(self, wallpaper, radius):
        super().__init__(wallpaper)
        self.wallpaper = wallpaper
        self.radius = radius
        self._blurred = None
        self._surface = QPixmap()
        self._dark = False

    @Slot(int)
    def set_radius(self, radius):
        if self.radius != radius:
            self.radius = radius
            self.invalidate()

    def invalidate(self):
        self._blurred = None
        self._surface = QPixmap()
        self.update()

    def set_dark(self, dark):
        if self._dark != dark:
            self._dark = dark
            self._surface = QPixmap()
            self.update()

    def _texture(self):
        if self._blurred is None:
            self._blurred = _blur(self.wallpaper, self.radius)
        if self._surface.isNull():
            image = self._blurred.filter(_tone_filter(self._dark))
            data = image.tobytes()
            source = QImage(data, *image.size, QImage.Format.Format_RGBA8888)
            self._surface = QPixmap.fromImage(source)
        return self._surface

    def draw(self, painter):
        if (
            self.opacity() <= 0
            or preferences().high_contrast
            or self.wallpaper.pixmap().isNull()
        ):
            return super().draw(painter)
        panels = _panel_path(self.wallpaper.window())
        if panels.isEmpty():
            return super().draw(painter)
        texture = self._texture()
        bounds = QRectF(self.wallpaper.rect())
        outside = QPainterPath()
        outside.addRect(bounds)
        painter.save()
        painter.setClipPath(outside.subtracted(panels), Qt.ClipOperation.IntersectClip)
        super().draw(painter)
        painter.restore()
        painter.save()
        painter.setClipPath(panels, Qt.ClipOperation.IntersectClip)
        painter.setOpacity(self.opacity() * painter.opacity())
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(bounds, texture, QRectF(texture.rect()))
        painter.restore()
