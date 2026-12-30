"""Fluent activity indicator with no ticking on hidden pages or clipped rows."""

from PySide6.QtCore import QEvent, QRectF
from PySide6.QtGui import QPainter
from qfluentwidgets import FluentIcon, IndeterminateProgressRing, qconfig

from app.widget.motion import can_animate, preferences
from app.widget.visual import accent


class ActivityRing(IndeterminateProgressRing):
    def __init__(self, parent, *, row=None, fallback=FluentIcon.PLAY):
        super().__init__(parent, start=False)
        self._row = row
        self._active = False
        self._spinning = False
        self._fallback = fallback
        preferences().changed.connect(self._refresh)
        qconfig.themeColorChanged.connect(self._refresh)
        qconfig.themeChanged.connect(self._refresh)

    def start(self):
        if self._row is not None and not self._active:
            self._row.installEventFilter(self)
        self._active = True
        self._refresh()

    def stop(self):
        if self._row is not None and self._active:
            self._row.removeEventFilter(self)
        self._active = False
        self._spin(False)

    def _refresh(self):
        if self._active:
            ink = accent()
            self.setCustomBarColor(ink, ink)
            self._spin(can_animate(self) and not self.visibleRegion().isEmpty())
            self.update()

    def _spin(self, enabled):
        if self._spinning != enabled:
            self._spinning = enabled
            if enabled:
                super().start()
            else:
                super().stop()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show):
            self._refresh()
        return False

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh()

    def hideEvent(self, event):
        self._spin(False)
        super().hideEvent(event)

    def paintEvent(self, event):
        if self._spinning:
            return super().paintEvent(event)
        if self._active:
            with QPainter(self) as painter:
                self._fallback.render(
                    painter,
                    QRectF(self.rect()).adjusted(2, 2, -2, -2),
                    fill=accent().name(),
                )
