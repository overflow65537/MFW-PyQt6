"""A determinate fill that can trail the reported fraction but never exceed it."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QProgressBar

from app.widget.motion import Transition
from app.widget.visual import TEXT, accent, alpha, color


class ProgressFill(Transition):
    def report(self, received: int, total: int, *, reset=False):
        fraction = min(max(received / total, 0), 1) if total > 0 else 0.0
        if reset or fraction < self.value:
            self.to(fraction, start=fraction)
        else:
            self.to(fraction)

    def draw(self, painter: QPainter, rect: QRectF):
        radius = rect.height() / 2
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(alpha(color(TEXT), 0.11))
        painter.drawRoundedRect(rect, radius, radius)
        if self.value > 0:
            filled = QRectF(rect)
            filled.setWidth(rect.width() * self.value)
            if self.target.layoutDirection() == Qt.LayoutDirection.RightToLeft:
                filled.moveRight(rect.right())
            painter.setClipRect(filled, Qt.ClipOperation.IntersectClip)
            painter.setBrush(accent())
            painter.drawRoundedRect(rect, radius, radius)
        painter.restore()


class DownloadProgress(QProgressBar):
    """Expose the real percentage to Qt and draw only the current operation."""

    def __init__(self, parent):
        super().__init__(parent)
        self.fill = ProgressFill(self)

    def report(self, received, total, *, reset=False):
        self.fill.report(received, total, reset=reset)
        self.setRange(0, 100 if total > 0 else 0)
        if total > 0:
            self.setValue(max(0, min(100, received * 100 // total)))

    def paintEvent(self, event):
        with QPainter(self) as painter:
            self.fill.draw(painter, QRectF(self.rect()))
