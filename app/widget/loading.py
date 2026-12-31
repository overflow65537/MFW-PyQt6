"""Delayed, bounded feedback for existing paint areas. No timer per item."""

from math import ceil
from time import monotonic

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import QLinearGradient

from app.widget.motion import (
    LOADING_DELAY_MS,
    can_animate,
    preferences,
    repaint_surface,
)
from app.widget.visual import TEXT, alpha, color


class LoadingFeedback(QObject):
    """Own a single wait interval. Consumers only paint missing content."""

    def __init__(self, surface, *, clock=monotonic):
        super().__init__(surface)
        self.surface = surface
        self.clock = clock
        self.started = None
        self.showing = False
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.setTimerType(Qt.TimerType.PreciseTimer)
        self.delay.timeout.connect(self.refresh)
        self.sweep = QVariantAnimation(self)
        self.sweep.setDuration(1600)
        self.sweep.setStartValue(-0.4)
        self.sweep.setEndValue(1.4)
        self.sweep.setEasingCurve(QEasingCurve.Type.InOutSine)
        self.sweep.setLoopCount(2)
        self.sweep.valueChanged.connect(self._redraw)
        surface.installEventFilter(self)
        preferences().changed.connect(self.refresh)

    def begin(self, started=None):
        self.end()
        self.started = self.clock() if started is None else started
        self.refresh()

    def end(self):
        self.started = None
        self._hide()

    def _hide(self):
        self.delay.stop()
        self.sweep.stop()
        if self.showing:
            self.showing = False
            repaint_surface(self.surface)

    def _redraw(self):
        repaint_surface(self.surface)

    def refresh(self):
        if self.started is None or not self.surface.isVisible():
            self._hide()
            return
        elapsed = (self.clock() - self.started) * 1000 - LOADING_DELAY_MS
        if elapsed < 0:
            self.delay.start(ceil(-elapsed))
            return
        self.delay.stop()
        self.showing = True
        if not can_animate(self.surface) or elapsed >= self.sweep.totalDuration():
            self.sweep.stop()
        elif self.sweep.state() != self.sweep.State.Running:
            self.sweep.start()
            self.sweep.setCurrentTime(int(elapsed))
        repaint_surface(self.surface)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Hide:
            self._hide()
        elif event.type() == QEvent.Type.Show:
            self.refresh()
        return False

    def brush(self, bounds: QRectF):
        ink = color(TEXT)
        base = alpha(ink, 0.09)
        if self.sweep.state() != self.sweep.State.Running:
            return base
        center = bounds.x() + bounds.width() * self.sweep.currentValue()
        radius = bounds.width() * 0.35
        gradient = QLinearGradient(center - radius, 0, center + radius, 0)
        gradient.setColorAt(0, base)
        gradient.setColorAt(0.5, alpha(ink, 0.17))
        gradient.setColorAt(1, base)
        return gradient
