"""Draw the same bounded wait on the two existing preview surfaces."""

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget
from qfluentwidgets import FluentIcon

from app.widget.loading import LoadingFeedback
from app.widget.visual import CAPTION, color


class PreviewPlaceholder(QWidget):
    def __init__(self, surface, feed, *, has_hint=False):
        super().__init__(surface)
        self.feed = feed
        self._has_hint = has_hint
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.loading = LoadingFeedback(self)
        surface.installEventFilter(self)
        feed.loading_changed.connect(self._sync)
        self._sync(feed.loading)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize:
            self.setGeometry(obj.rect())
        return False

    def _sync(self, waiting):
        if not waiting:
            self.loading.end()
            self.hide()
            return
        parent = self.parentWidget()
        if parent is None:
            return
        self.setGeometry(parent.rect())
        self.show()
        self.loading.begin(self.feed.loading_since)

    def paintEvent(self, event):
        if not self.loading.showing or not self.feed.loading:
            return
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self.loading.brush(rect))
            painter.drawRoundedRect(rect, 8, 8)
            size = min(36 if self._has_hint else 28, rect.height() * 0.3)
            center = rect.center()
            if self._has_hint:
                center.setY(center.y() - 24 - size / 2)
            box = QRectF(0, 0, size, size)
            box.moveCenter(center)
            FluentIcon.VIDEO.render(painter, box, fill=color(CAPTION).name())
