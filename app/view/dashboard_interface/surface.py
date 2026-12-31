from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QFrame, QWidget


class LiquidGlassHeroCard(QFrame):
    """Mouse-reactive liquid glass hero surface."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self._hover_strength = 0.0
        self._target_hover_strength = 0.0
        self._glow_pos = QPointF(0.5, 0.45)
        self._target_glow_pos = QPointF(0.5, 0.45)
        self._base_colors = (
            QColor("#47302d"),
            QColor("#7f5f59"),
            QColor("#6e544f"),
        )
        self._border_color = QColor("#9a7770")
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick_liquid_motion)

    def set_palette(
        self,
        start: QColor,
        middle: QColor,
        end: QColor,
        border: QColor,
    ) -> None:
        self._base_colors = (QColor(start), QColor(middle), QColor(end))
        self._border_color = QColor(border)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        rect = self.rect()
        if rect.width() > 0 and rect.height() > 0:
            self._target_glow_pos = QPointF(
                event.position().x() / rect.width(),
                event.position().y() / rect.height(),
            )
        self._target_hover_strength = 1.0
        if not self._timer.isActive():
            self._timer.start()
        super().mouseMoveEvent(event)

    def enterEvent(self, event) -> None:
        self._target_hover_strength = 1.0
        if not self._timer.isActive():
            self._timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._target_hover_strength = 0.0
        self._target_glow_pos = QPointF(0.62, 0.36)
        if not self._timer.isActive():
            self._timer.start()
        super().leaveEvent(event)

    def _tick_liquid_motion(self) -> None:
        self._glow_pos = QPointF(
            self._glow_pos.x()
            + (self._target_glow_pos.x() - self._glow_pos.x()) * 0.18,
            self._glow_pos.y()
            + (self._target_glow_pos.y() - self._glow_pos.y()) * 0.18,
        )
        self._hover_strength += (
            self._target_hover_strength - self._hover_strength
        ) * 0.16

        if (
            abs(self._hover_strength - self._target_hover_strength) < 0.01
            and abs(self._glow_pos.x() - self._target_glow_pos.x()) < 0.003
            and abs(self._glow_pos.y() - self._target_glow_pos.y()) < 0.003
        ):
            self._hover_strength = self._target_hover_strength
            self._glow_pos = QPointF(self._target_glow_pos)
            self._timer.stop()
        self.update()

    def paintEvent(self, event) -> None:
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if rect.width() <= 0 or rect.height() <= 0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        path = QPainterPath()
        path.addRoundedRect(rect, 18, 18)
        painter.setClipPath(path)

        start, middle, end = self._base_colors
        base = QLinearGradient(rect.topLeft(), rect.bottomRight())
        base.setColorAt(0.0, self._with_alpha(start, 235))
        base.setColorAt(0.48, self._with_alpha(middle, 220))
        base.setColorAt(1.0, self._with_alpha(end, 235))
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
        radius = max(rect.width(), rect.height()) * (0.34 + self._hover_strength * 0.12)

        glow = QRadialGradient(QPointF(cx, cy), radius)
        glow.setColorAt(0.0, QColor(255, 255, 255, int(74 + self._hover_strength * 78)))
        glow.setColorAt(
            0.28, QColor(255, 210, 220, int(34 + self._hover_strength * 52))
        )
        glow.setColorAt(
            0.58, QColor(126, 164, 255, int(20 + self._hover_strength * 28))
        )
        glow.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillPath(path, glow)

        shadow = QRadialGradient(
            QPointF(
                rect.left() + rect.width() * 0.82, rect.top() + rect.height() * 0.98
            ),
            rect.width() * 0.58,
        )
        shadow.setColorAt(0.0, QColor(0, 0, 0, 52))
        shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillPath(path, shadow)

    def _paint_glass_sheen(
        self, painter: QPainter, rect: QRectF, path: QPainterPath
    ) -> None:
        sheen = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        sheen.setColorAt(0.0, QColor(255, 255, 255, 34))
        sheen.setColorAt(0.34, QColor(255, 255, 255, 8))
        sheen.setColorAt(1.0, QColor(0, 0, 0, 38))
        painter.fillPath(path, sheen)

        band = QLinearGradient(
            QPointF(rect.left(), rect.top() + rect.height() * 0.08),
            QPointF(rect.right(), rect.top() + rect.height() * 0.58),
        )
        band.setColorAt(0.0, QColor(255, 255, 255, 0))
        band.setColorAt(
            0.48, QColor(255, 255, 255, int(24 + self._hover_strength * 20))
        )
        band.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillPath(path, band)

    def _paint_edge(self, painter: QPainter, rect: QRectF) -> None:
        border_alpha = int(120 + self._hover_strength * 72)
        painter.setPen(QPen(self._with_alpha(self._border_color, border_alpha), 1.2))
        painter.drawRoundedRect(rect.adjusted(0.4, 0.4, -0.4, -0.4), 18, 18)

        highlight = QRectF(rect).adjusted(1.8, 1.8, -1.8, -1.8)
        painter.setPen(
            QPen(QColor(255, 255, 255, int(42 + self._hover_strength * 48)), 1)
        )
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
