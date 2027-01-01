"""A small light change over the header area, never a moving page."""

from PySide6.QtCore import QEasingCurve, Qt
from PySide6.QtGui import QLinearGradient, QPainter
from PySide6.QtWidgets import QWidget

from app.widget.motion import PAGE_MS, Transition, can_animate, preferences
from app.widget.visual import accent, alpha


class PageArrival(QWidget):
    def __init__(self, stack):
        super().__init__(stack)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()
        self.tone = Transition(self)
        self.tone.setEasingCurve(QEasingCurve.Type.OutQuad)
        self.tone.finished.connect(self.hide)
        preferences().changed.connect(self.hide)
        stack.currentChanged.connect(self.play)

    def play(self):
        stack = self.parentWidget()
        if stack is None or not can_animate(stack):
            self.hide()
            return
        self.setGeometry(0, 0, stack.width(), min(132, stack.height()))
        self.show()
        self.raise_()
        self.tone.to(0, PAGE_MS, start=1)

    def paintEvent(self, event):
        if self.tone.value:
            with QPainter(self) as painter:
                glow = QLinearGradient(0, 0, 0, self.height())
                ink = accent()
                glow.setColorAt(0, alpha(ink, 0.09 * self.tone.value))
                glow.setColorAt(1, alpha(ink, 0))
                painter.fillRect(self.rect(), glow)
