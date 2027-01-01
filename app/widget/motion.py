"""Application accessibility hints and interruptible, paint-only transitions."""

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    Qt,
    QVariantAnimation,
    Signal,
    Slot,
)
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QStyle, QWidget

PRESS_MS = 100
HOVER_MS = 150
CONTENT_MS = 200
PAGE_MS = 240
LOADING_DELAY_MS = 150


class VisualPreferences(QObject):
    """Keep the Qt hints alive. Older Qt builds only expose the style hint."""

    changed = Signal()

    def __init__(self, app):
        super().__init__(app)
        self._style = app.styleHints()
        self._hints = getattr(self._style, "accessibility", lambda: None)()
        self._static = False
        for name in ("motionPreferenceChanged", "contrastPreferenceChanged"):
            signal = getattr(self._hints, name, None)
            if signal is not None:
                signal.connect(self._refresh)
        self._refresh()

    @Slot()
    def _refresh(self):
        hints = self._hints
        self.high_contrast = (
            hints is not None
            and hasattr(hints, "contrastPreference")
            and hints.contrastPreference() == Qt.ContrastPreference.HighContrast
        )
        if hints is not None and hasattr(hints, "motionPreference"):
            reduced = hints.motionPreference() == Qt.MotionPreference.ReducedMotion
        else:
            reduced = not QApplication.style().styleHint(
                QStyle.StyleHint.SH_Widget_Animate
            )
        self.reduced = reduced or self.high_contrast or self._static
        self.changed.emit()

    def set_static(self, enabled: bool):
        """Allow the probe to request static rendering without changing OS preferences."""
        if self._static != enabled:
            self._static = enabled
            self._refresh()


def preferences() -> VisualPreferences:
    app = QApplication.instance()
    if app is None:
        raise RuntimeError("Visual preferences require an application")
    current = getattr(app, "_mfw_visual_preferences", None)
    if current is None:
        current = VisualPreferences(app)
        setattr(app, "_mfw_visual_preferences", current)
    return current


def can_animate(target: QWidget) -> bool:
    return (
        target.isVisible()
        and not target.window().isMinimized()
        and not preferences().reduced
    )


def repaint_surface(target: QWidget):
    # Qt owns the viewport and can replace it during a view's lifetime.
    area = target.viewport() if isinstance(target, QAbstractScrollArea) else target
    area.update()


class Transition(QVariantAnimation):
    """One interpolated paint value. No work depends on the final frame."""

    def __init__(self, target: QWidget, value=0.0):
        super().__init__(target)
        self.target = target
        self.value = self.goal = float(value)
        self.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.valueChanged.connect(self._draw)
        target.installEventFilter(self)
        preferences().changed.connect(self.settle)

    def to(self, value: float, duration=HOVER_MS, *, start=None):
        if start is None and value == self.goal:
            return
        self.stop()
        self.goal = float(value)
        initial = self.value if start is None else float(start)
        if initial == self.goal or not can_animate(self.target):
            self.settle()
            return
        self.setDuration(duration)
        self.setStartValue(initial)
        self.setEndValue(self.goal)
        self._draw(initial)
        self.start()

    @Slot()
    def settle(self):
        self.stop()
        self._draw(self.goal)

    def _draw(self, value):
        self.value = value
        repaint_surface(self.target)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Hide and self.state() == self.State.Running:
            self.settle()
        return False
