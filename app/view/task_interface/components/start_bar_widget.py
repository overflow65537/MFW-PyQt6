from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QWidget
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import TransparentPushButton, isDarkTheme

from app.view.task_interface.components.panel_splitter import START_BAR_TOP_MARGIN
from app.widget.motion import Transition, preferences
from app.widget.visual import (
    ERROR,
    TEXT,
    ButtonFeedback,
    PanelCard,
    accent,
    alpha,
    color,
    mix,
)


class RunButton(TransparentPushButton):
    """The command and accessible label change immediately. Only the ink interpolates."""

    def _postInit(self):
        self.feedback = ButtonFeedback(self)
        self.stopping = Transition(self)

    def show_action(self, text, stop):
        self.setText(text)
        self.setIcon(FIF.CLOSE if stop else FIF.PLAY)
        self.stopping.to(float(stop))

    def paintEvent(self, event):
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        level = self.feedback.value
        base = mix(accent(), color(ERROR), self.stopping.value)
        foreground = QColor("#101619" if isDarkTheme() else "#ffffff")
        if preferences().high_contrast:
            base = self.palette().highlight().color()
            foreground = self.palette().highlightedText().color()
        if not self.isEnabled():
            base = alpha(color(TEXT), 0.08)
            foreground = alpha(color(TEXT), 0.56)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            gradient.setColorAt(0, base.lighter(round(103 + 2 * level)))
            gradient.setColorAt(1, base.darker(round(101 + 3 * level)))
            painter.setBrush(gradient)
            painter.setPen(alpha(base, 0.15))
            painter.drawRoundedRect(rect, 6, 6)
            if self.hasFocus():
                painter.setPen(QPen(foreground, 1.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 4, 4)

            # Use the existing icon slot without changing the button's size hint.
            width = self.fontMetrics().horizontalAdvance(self.text())
            left = rect.center().x() - (width + 22) / 2
            painter.setPen(foreground)
            painter.drawText(
                QRectF(left + 22, 0, width, self.height()),
                Qt.AlignmentFlag.AlignCenter,
                self.text(),
            )
            painter.translate(left + 8, rect.center().y())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(foreground)
            if self.stopping.goal:
                painter.drawRoundedRect(QRectF(-5, -5, 10, 10), 2, 2)
            else:
                painter.drawPolygon(
                    QPolygonF([QPointF(-4, -6), QPointF(6, 0), QPointF(-4, 6)])
                )


class StartBarWidget(QWidget):
    """启动栏组件"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.run_button = RunButton(self.tr("Start"), self, FIF.PLAY)
        self.start_bar = PanelCard()
        self.start_bar.setClickEnabled(False)
        self.start_bar.setBorderRadius(8)
        self.start_bar_layout = QHBoxLayout(self.start_bar)
        self.start_bar_layout.addWidget(self.run_button)
        self.start_bar_main_layout = QHBoxLayout(self)
        self.start_bar_main_layout.setContentsMargins(0, START_BAR_TOP_MARGIN, 0, 0)
        self.start_bar_main_layout.setSpacing(0)
        self.start_bar_main_layout.addWidget(self.start_bar)
