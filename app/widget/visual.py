"""Colors and in-place Fluent surfaces. Painting here never changes a size hint."""

from functools import lru_cache
from weakref import WeakKeyDictionary

from PySide6.QtCore import QEvent, QObject, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QApplication
from qfluentwidgets import (
    BodyLabel,
    FluentLabelBase,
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


def set_text_color(label: FluentLabelBase, pair: tuple[str, str]) -> None:
    light, dark = pair
    label.setTextColor(QColor(light), QColor(dark))


def color(pair):
    if preferences().high_contrast:
        return QApplication.palette().windowText().color()
    return QColor(pair[isDarkTheme()])


def alpha(base: QColor, opacity: float) -> QColor:
    result = QColor(base)
    result.setAlphaF(max(0.0, min(opacity, 1.0)))
    return result


def mix(first: QColor, second: QColor, amount: float) -> QColor:
    def blend(a: float, b: float) -> float:
        return a + (b - a) * amount

    return QColor.fromRgbF(
        blend(first.redF(), second.redF()),
        blend(first.greenF(), second.greenF()),
        blend(first.blueF(), second.blueF()),
        blend(first.alphaF(), second.alphaF()),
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


def visible_panels(window):
    """Keep only weak references. Never walk the widget tree while painting."""
    if not hasattr(window, "_mfw_panels"):
        window._mfw_panels = WeakKeyDictionary()
    return window._mfw_panels


class PanelGroup(QObject):
    """Register a page's existing Fluent surfaces without replacing the controls."""

    def __init__(self, page, cards):
        super().__init__(page)
        self._cards = WeakKeyDictionary(cards)
        page.installEventFilter(self)

    def eventFilter(self, page, event):
        if event.type() == QEvent.Type.Show:
            visible_panels(page.window()).update(self._cards)
        elif event.type() == QEvent.Type.Hide:
            active = visible_panels(page.window())
            for card in self._cards:
                active.pop(card, None)
        return False


class PanelCard(SimpleCardWidget):
    """A translucent surface. Only the wallpaper behind it may be blurred."""

    def showEvent(self, event):
        super().showEvent(event)
        parent = self.parentWidget()
        while parent is not None and not parent.isWindow():
            if isinstance(parent, PanelCard):
                # Nested log entries already share the outer card's backdrop.
                return
            parent = parent.parentWidget()
        visible_panels(self.window())[self] = self.getBorderRadius()

    def hideEvent(self, event):
        visible_panels(self.window()).pop(self, None)
        super().hideEvent(event)

    def _updateBackgroundColor(self):
        # SimpleCardWidget would also run a background animation on every theme change.
        self.update()

    def paintEvent(self, e):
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
            # Let the compositor's Mica tint pass through the whole card.
            # Leave headroom for the list's selection and hover overlays.
            fill.setColorAt(
                0, QColor(112, 116, 122, 38) if dark else QColor(255, 255, 255, 155)
            )
            fill.setColorAt(
                1, QColor(103, 106, 113, 28) if dark else QColor(255, 255, 255, 116)
            )
            painter.setBrush(fill)
            rim = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            rim.setColorAt(
                0, QColor(255, 255, 255, 39) if dark else QColor(40, 55, 75, 23)
            )
            rim.setColorAt(
                1, QColor(255, 255, 255, 14) if dark else QColor(40, 55, 75, 37)
            )
            painter.setPen(QPen(rim, 1))
        painter.drawRoundedRect(rect, radius, radius)


class SectionIcon(IconWidget):
    """A Fluent glyph on a lightly tinted tile, inside the existing icon slot."""

    # Fluent wraps the base constructor in a singledispatchmethod descriptor.
    def __init__(  # pyright: ignore[reportIncompatibleVariableOverride]
        self, glyph, parent=None
    ):
        super().__init__(parent)
        self.setIcon(glyph)
        self.glyph = glyph
        qconfig.themeColorChanged.connect(self.update)
        qconfig.themeChanged.connect(self.update)

    def paintEvent(self, e):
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

    def paintEvent(self, e):
        if not self.isEnabled() or not self.icon().isNull():
            return super().paintEvent(e)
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

    def paintEvent(self, e):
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
