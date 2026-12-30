"""Local, non-blocking feedback in the existing option card."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QLinearGradient, QPainter

from app.widget.loading import LoadingFeedback
from app.widget.motion import CONTENT_MS, Transition
from app.widget.visual import PanelCard, accent, alpha


class OptionCard(PanelCard):
    def __init__(self):
        super().__init__()
        self.loading = LoadingFeedback(self)
        self.reveal = Transition(self)

    def reset_feedback(self):
        self.loading.end()
        self.reveal.to(0, start=0)

    def present(self):
        self.loading.end()
        self.reveal.to(0, CONTENT_MS, start=1)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.loading.showing and not self.reveal.value:
            return
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            if self.loading.showing:
                # Unknown form heights. Only use the card's existing top inset.
                line = QRectF(12, 2, max(0, self.width() - 24), 3)
                painter.setBrush(self.loading.brush(line))
                painter.drawRoundedRect(line, 1.5, 1.5)
                return
            bounds = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            tint = QLinearGradient(0, 0, 0, min(200, bounds.height()))
            tint.setColorAt(0, alpha(accent(), 0.10 * self.reveal.value))
            tint.setColorAt(1, alpha(accent(), 0))
            painter.setBrush(tint)
            painter.drawRoundedRect(bounds, 7, 7)
