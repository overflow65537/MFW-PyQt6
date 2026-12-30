"""Colors and in-place Fluent surfaces. Painting here never changes a size hint."""

from functools import lru_cache

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QApplication
from qfluentwidgets import (
    BodyLabel,
    IconWidget,
    PrimaryPushButton,
    SimpleCardWidget,
    ToolButton,
    isDarkTheme,
    qconfig,
    themeColor,
)

from app.widget.motion import PRESS_MS, Transition, preferences

TEXT = ("#1b1b1b", "#fafafa")
SECONDARY = ("#525861", "#c6c8cd")
CAPTION = ("#5e6670", "#b1b4bc")
SUCCESS = ("#0d6b39", "#7ddba2")
WARNING = ("#8b5200", "#ffcb70")
ERROR = ("#b3261e", "#ff9892")
INFO = ("#1261a0", "#8ccbff")


def color(pair):
    if preferences().high_contrast:
        return QApplication.palette().windowText().color()
    return QColor(pair[isDarkTheme()])


def alpha(base: QColor, opacity: float) -> QColor:
    result = QColor(base)
    result.setAlphaF(max(0.0, min(opacity, 1.0)))
    return result


def mix(first: QColor, second: QColor, amount: float) -> QColor:
    return QColor.fromRgbF(
        *(a + (b - a) * amount for a, b in zip(first.getRgbF(), second.getRgbF()))
    )


def luminance(c: QColor) -> float:
    def linear(v):
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * linear(c.redF())
        + 0.7152 * linear(c.greenF())
        + 0.0722 * linear(c.blueF())
    )


@lru_cache(maxsize=32)
def _ink(rgb: int, dark: bool) -> int:
    """Retain the theme hue, even when the user's accent is nearly white or black."""
    base = QColor.fromRgb(rgb)
    end = QColor("#ffffff" if dark else "#000000")
    for step in range(21):
        candidate = mix(base, end, step / 20)
        lightness = luminance(candidate)
        if (dark and lightness >= 0.34) or (not dark and lightness <= 0.145):
            return candidate.rgb()
    return end.rgb()


def accent():
    if preferences().high_contrast:
        return QApplication.palette().highlight().color()
    return QColor.fromRgb(_ink(themeColor().rgb(), isDarkTheme()))


class PanelCard(SimpleCardWidget):
    """One subtle rim within the original card bounds, including on custom backgrounds."""

    def _updateBackgroundColor(self):
        # SimpleCardWidget would also run a background animation on every theme change.
        self.update()

    def paintEvent(self, event):
        paint_panel(self, self.getBorderRadius())


def paint_panel(widget, radius):
    rect = QRectF(widget.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
    with QPainter(widget) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if preferences().high_contrast:
            painter.setPen(widget.palette().windowText().color())
            painter.setBrush(widget.palette().window())
        else:
            dark = isDarkTheme()
            fill = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            fill.setColorAt(
                0, QColor(54, 54, 54, 220) if dark else QColor(255, 255, 255, 235)
            )
            fill.setColorAt(
                1, QColor(48, 48, 48, 218) if dark else QColor(255, 255, 255, 217)
            )
            painter.setBrush(fill)
            painter.setPen(
                QColor(255, 255, 255, 22) if dark else QColor(33, 54, 79, 30)
            )
        painter.drawRoundedRect(rect, radius, radius)


class SectionIcon(IconWidget):
    """A Fluent glyph on a lightly tinted tile, inside the existing icon slot."""

    def __init__(self, glyph, parent=None):
        super().__init__(parent)
        self.setIcon(glyph)
        self.glyph = glyph
        qconfig.themeColorChanged.connect(self.update)
        qconfig.themeChanged.connect(self.update)

    def paintEvent(self, event):
        ink = accent()
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(alpha(ink, 0.10))
            painter.drawRoundedRect(self.rect(), 5, 5)
            self.glyph.render(
                painter, QRectF(self.rect()).adjusted(3, 3, -3, -3), fill=ink.name()
            )


class SectionTitle(BodyLabel):
    """Keep the original font metrics in the layout and fall back for long titles."""

    def paintEvent(self, event):
        if not paint_title(self):
            super().paintEvent(event)


def paint_title(label, *, size=None):
    font = label.font()
    if size:
        font.setPixelSize(size)
    font.setWeight(QFont.Weight.DemiBold)
    metrics = QFontMetrics(font)
    rect = label.contentsRect()
    if (
        metrics.horizontalAdvance(label.text()) > rect.width()
        or metrics.height() > rect.height()
    ):
        return False
    with QPainter(label) as painter:
        painter.setFont(font)
        painter.setPen(color(TEXT))
        painter.drawText(rect, label.alignment(), label.text())
    return True


class ButtonFeedback(Transition):
    """Keep hit testing and keyboard activation in the underlying Qt button."""

    def __init__(self, button):
        super().__init__(button)
        button.pressed.connect(self._press)
        button.released.connect(self._release)
        qconfig.themeColorChanged.connect(button.update)

    def _press(self):
        self.to(2.0, PRESS_MS)

    def _release(self):
        self.to(float(self.target.underMouse()), PRESS_MS)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.Type.Hide, QEvent.Type.EnabledChange):
            self.goal = 0.0
            self.settle()
        elif kind == QEvent.Type.Leave:
            self.to(0.0)
        elif kind == QEvent.Type.Enter and obj.isEnabled():
            self.to(2.0 if obj.isDown() else 1.0)
        return False


class PrimaryAction(PrimaryPushButton):
    """Keep Fluent's text button sizing, shortcuts and disabled appearance."""

    def _postInit(self):
        self.feedback = ButtonFeedback(self)
        self.role = "primary"

    def paintEvent(self, event):
        if not self.isEnabled() or not self.icon().isNull():
            return super().paintEvent(event)
        ink = accent()
        foreground = QColor("#101619" if isDarkTheme() else "#ffffff")
        if preferences().high_contrast:
            foreground = self.palette().highlightedText().color()
        if self.role == "secondary":
            foreground, ink = color(TEXT), alpha(color(TEXT), 0.045)
        elif self.role == "restart" and not preferences().high_contrast:
            foreground, ink = color(WARNING), alpha(color(WARNING), 0.085)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(alpha(foreground, 0.18))
            painter.setBrush(ink)
            painter.drawRoundedRect(rect, 5, 5)
            if self.feedback.value:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(alpha(foreground, self.feedback.value * 0.035))
                painter.drawRoundedRect(rect, 5, 5)
            painter.setPen(foreground)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())
            if self.hasFocus():
                painter.setPen(QPen(foreground, 1.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 3, 3)


class ActionButton(ToolButton):
    def _postInit(self):
        self.feedback = ButtonFeedback(self)

    def paintEvent(self, event):
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if not self.isEnabled():
                painter.setOpacity(0.4)
            level = self.feedback.value
            ink = accent()
            painter.setBrush(alpha(ink, 0.035 + 0.08 * level))
            painter.setPen(
                QPen(ink, 2) if self.hasFocus() else alpha(ink, 0.16 * level)
            )
            painter.drawRoundedRect(rect, 5, 5)
            size = min(16, self.height() - 8) * (1 - 0.02 * max(0, level - 1))
            box = QRectF(0, 0, size, size)
            box.moveCenter(rect.center())
            self._drawIcon(self._icon, painter, box)
