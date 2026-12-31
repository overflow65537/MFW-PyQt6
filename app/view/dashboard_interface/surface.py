from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QFrame, QWidget

from app.widget.motion import Transition, can_animate, preferences
from app.widget.visual import luminance, mix


def hero_palette(stops):
    """Keep cover hues while reserving contrast for the brightest moving highlight."""
    dark_ink = QColor("#10151e")
    white = QColor("#ffffff")
    black = QColor("#000000")
    if all(luminance(mix(c, black, 0.20)) >= 0.28 for c in stops):
        return dark_ink, stops

    def for_white_text(base):
        # The three light overlays together contribute less than 18% white.
        for step in range(21):
            candidate = mix(base, black, step / 20)
            if luminance(mix(candidate, white, 0.18)) <= 0.17:
                return candidate
        return black

    return white, tuple(for_white_text(stop) for stop in stops)


class LiquidGlassHeroCard(QFrame):
    """Mouse-reactive liquid glass hero surface."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self._hover = Transition(self)
        self._glow_pos = QPointF(0.62, 0.36)
        self._base_colors = (
            QColor("#47302d"),
            QColor("#7f5f59"),
            QColor("#6e544f"),
        )
        self._border_color = QColor("#9a7770")
        preferences().changed.connect(self._reset)

    def set_palette(
        self,
        start: QColor,
        middle: QColor,
        end: QColor,
        border: QColor,
    ) -> None:
        self._base_colors = (QColor(start), QColor(middle), QColor(end))
        self._border_color = QColor(border)
        self._reset()

    def _reset(self):
        self._hover.to(0, start=0)
        self._glow_pos = QPointF(0.62, 0.36)
        self.update()

    def mouseMoveEvent(self, event):
        if can_animate(self) and self.width() and self.height():
            self._glow_pos = QPointF(
                event.position().x() / self.width(),
                event.position().y() / self.height(),
            )
            self._hover.to(1)
            self.update()
        super().mouseMoveEvent(event)

    def enterEvent(self, event):
        if can_animate(self):
            self._hover.to(1)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover.to(0)
        super().leaveEvent(event)

    def hideEvent(self, event):
        self._reset()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if rect.width() <= 0 or rect.height() <= 0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        path = QPainterPath()
        path.addRoundedRect(rect, 18, 18)
        painter.setClipPath(path)

        if preferences().high_contrast:
            painter.fillPath(path, self.palette().window())
            painter.setPen(QPen(self.palette().windowText(), 2))
            painter.drawPath(path)
            painter.end()
            return

        start, middle, end = self._base_colors
        base = QLinearGradient(rect.topLeft(), rect.bottomRight())
        base.setColorAt(0.0, start)
        base.setColorAt(0.48, middle)
        base.setColorAt(1.0, end)
        painter.fillPath(path, base)

        self._paint_liquid_glow(painter, rect, path)
        self._paint_glass_sheen(painter, rect, path)
        self._paint_edge(painter, rect)

        painter.setClipping(False)
        painter.end()

    def _paint_liquid_glow(
        self, painter: QPainter, rect: QRectF, path: QPainterPath
    ) -> None:
        cx = rect.left() + rect.width() * self._glow_pos.x()
        cy = rect.top() + rect.height() * self._glow_pos.y()
        radius = max(rect.width(), rect.height()) * (0.34 + self._hover.value * 0.12)

        glow = QRadialGradient(QPointF(cx, cy), radius)
        glow.setColorAt(0.0, QColor(255, 255, 255, int(8 + self._hover.value * 18)))
        glow.setColorAt(0.28, QColor(255, 210, 220, int(6 + self._hover.value * 12)))
        glow.setColorAt(0.58, QColor(126, 164, 255, int(4 + self._hover.value * 8)))
        glow.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillPath(path, glow)

        shadow = QRadialGradient(
            QPointF(
                rect.left() + rect.width() * 0.82, rect.top() + rect.height() * 0.98
            ),
            rect.width() * 0.58,
        )
        shadow.setColorAt(0.0, QColor(0, 0, 0, 28))
        shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillPath(path, shadow)

    def _paint_glass_sheen(
        self, painter: QPainter, rect: QRectF, path: QPainterPath
    ) -> None:
        sheen = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        sheen.setColorAt(0.0, QColor(255, 255, 255, 10))
        sheen.setColorAt(0.34, QColor(255, 255, 255, 8))
        sheen.setColorAt(1.0, QColor(0, 0, 0, 18))
        painter.fillPath(path, sheen)

        band = QLinearGradient(
            QPointF(rect.left(), rect.top() + rect.height() * 0.08),
            QPointF(rect.right(), rect.top() + rect.height() * 0.58),
        )
        band.setColorAt(0.0, QColor(255, 255, 255, 0))
        band.setColorAt(0.48, QColor(255, 255, 255, int(5 + self._hover.value * 4)))
        band.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillPath(path, band)

    def _paint_edge(self, painter: QPainter, rect: QRectF) -> None:
        border_alpha = int(120 + self._hover.value * 72)
        painter.setPen(QPen(self._with_alpha(self._border_color, border_alpha), 1.2))
        painter.drawRoundedRect(rect.adjusted(0.4, 0.4, -0.4, -0.4), 18, 18)

        highlight = QRectF(rect).adjusted(1.8, 1.8, -1.8, -1.8)
        painter.setPen(QPen(QColor(255, 255, 255, int(42 + self._hover.value * 48)), 1))
        painter.drawRoundedRect(highlight, 16, 16)

    def _with_alpha(self, color: QColor, alpha: int) -> QColor:
        adjusted = QColor(color)
        adjusted.setAlpha(max(0, min(255, alpha)))
        return adjusted


def build_dashboard_stylesheet() -> str:
    return """
QWidget#DashboardInterface,
QWidget#V5DashboardContent {
    background: transparent;
}

QScrollArea#V5DashboardScroll {
    border: none;
    background: transparent;
}

QLabel#V5HeroTitle {
    font-size: 44px;
    font-weight: 700;
}

QLabel#V5HeroSubtitle {
    font-size: 22px;
    font-weight: 500;
}

QLabel#V5HeroVersion {
    font-size: 14px;
    font-weight: 600;
}

QFrame#V5HeroImageStage {
    border-radius: 18px;
}

QLabel#V5HeroImageBackdrop {
    border-radius: 16px;
    background: transparent;
}

QLabel#V5HeroImage {
    border-radius: 14px;
}

QLabel#V5SectionTitle {
    font-size: 26px;
    font-weight: 650;
}

QLabel#V5InfoKey {
    font-size: 15px;
}

QLabel#V5InfoValue {
    font-size: 18px;
    font-weight: 600;
}

QLabel#V5ActionTitle {
    font-size: 21px;
    font-weight: 600;
}

QLabel#V5ActionDesc {
    font-size: 14px;
}

QLabel#V5ActionArrow {
    font-size: 30px;
    font-weight: 600;
}
"""
