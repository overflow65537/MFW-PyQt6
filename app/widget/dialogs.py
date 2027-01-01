"""Keep Fluent layout and validation. Only the backdrop fades on entry."""

from PySide6.QtCore import QVariantAnimation
from PySide6.QtWidgets import QDialog, QGraphicsOpacityEffect
from qfluentwidgets import InfoBar as FluentInfoBar
from qfluentwidgets import MessageBox as FluentMessageBox
from qfluentwidgets import MessageBoxBase as FluentMessageBoxBase

from app.widget.motion import Transition, can_animate, preferences


class _MaskOpacity(Transition):
    def __init__(self, mask):
        super().__init__(mask, 1)
        self.effect = QGraphicsOpacityEffect(mask)
        self.effect.setOpacity(1)
        mask.setGraphicsEffect(self.effect)

    def _draw(self, value):
        self.value = value
        self.effect.setOpacity(value)
        self.effect.setEnabled(value != 1)


class _DialogMotion:
    _answered_once = False
    _shade: _MaskOpacity | None = None

    def showEvent(self, e):
        # Fluent normally fades the whole dialog and defers QDialog.done().
        # Keep the controls fully visible from the first frame.
        self._answered_once = False
        assert isinstance(self, QDialog)
        QDialog.showEvent(self, e)
        mask = getattr(self, "windowMask", None)
        if mask is not None and can_animate(self):
            if self._shade is None:
                self._shade = _MaskOpacity(mask)
            self._shade.to(1, 220, start=0.35)

    def done(self, code):
        if self._answered_once:
            return
        self._answered_once = True
        if self._shade is not None:
            self._shade.settle()
        assert isinstance(self, QDialog)
        QDialog.done(self, code)


class MessageBoxBase(_DialogMotion, FluentMessageBoxBase):
    pass


class MessageBox(_DialogMotion, FluentMessageBox):
    pass


class InfoBar(FluentInfoBar):
    """Keep Fluent's positioning, reading timeout and explicit close behavior."""

    @classmethod
    def new(cls, *args, **kwargs):
        bar = cls(*args, **kwargs)
        preferences().changed.connect(bar._settle)
        bar.opacityAni.stateChanged.connect(bar._settle)
        bar.show()
        bar._settle()
        return bar

    def _settle(self):
        if not preferences().reduced:
            return
        # Optional properties installed by the position manager on show.
        for key in ("slideAni", "dropAni"):
            animation = self.property(key)
            if isinstance(animation, QVariantAnimation):
                animation.setDuration(0)
                if animation.state() == animation.State.Running:
                    animation.setCurrentTime(0)
        fade = self.opacityAni
        if fade.state() == fade.State.Running:
            fade.setCurrentTime(fade.duration())
