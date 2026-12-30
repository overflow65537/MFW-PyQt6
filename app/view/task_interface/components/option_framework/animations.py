"""One reversible height transition per branch, including a synchronous fill path."""

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPropertyAnimation

from app.widget.motion import CONTENT_MS, can_animate, preferences


class HeightAnimator(QObject):
    def __init__(self, target, duration=CONTENT_MS, parent=None):
        super().__init__(parent or target)
        self._target = target
        self._animation = QPropertyAnimation(target, b"maximumHeight", self)
        self._animation.setDuration(duration)
        self._animation.finished.connect(self._finish)
        self._expanded = False
        self._on_hidden = None
        target.installEventFilter(self)
        preferences().changed.connect(self._settle)

    def set_expanded(self, visible, *, animate, on_hidden):
        target = self._target
        self._animation.stop()
        self._expanded = visible
        self._on_hidden = None if visible else on_hidden
        current = (
            0 if target.isHidden() else min(target.height(), target.maximumHeight())
        )
        target.setEnabled(visible)
        if visible:
            target.show()
        if not animate or not can_animate(target):
            self._finish()
            return
        end = max(0, target.sizeHint().height()) if visible else 0
        if current == end:
            self._finish()
            return
        # The first few pixels are layout margins. A slow start can hide the
        # first painted child for several frames on compact branches.
        self._animation.setEasingCurve(
            QEasingCurve.Type.OutCubic if visible else QEasingCurve.Type.InOutCubic
        )
        self._animation.setStartValue(current)
        self._animation.setEndValue(end)
        self._animation.start()

    def _finish(self):
        callback, self._on_hidden = self._on_hidden, None
        self._target.setMaximumHeight(16777215 if self._expanded else 0)
        if not self._expanded:
            self._target.hide()
            if callback:
                callback()

    def _settle(self):
        if self._animation.state() == QPropertyAnimation.State.Running:
            self._animation.stop()
            self._finish()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Hide:
            self._settle()
        elif (
            event.type() == QEvent.Type.LayoutRequest
            and self._expanded
            and self._animation.state() == QPropertyAnimation.State.Running
        ):
            height = obj.sizeHint().height()
            if height > 0 and height != self._animation.endValue():
                self._animation.setEndValue(height)
        return False
