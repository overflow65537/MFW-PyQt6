from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    IconWidget,
    PrimaryPushButton,
    SimpleCardWidget,
)
from qfluentwidgets import FluentIcon as FIF


class _ActionCard(SimpleCardWidget):
    clicked = Signal()

    def __init__(
        self,
        *,
        icon,
        title: str,
        description: str,
        on_click: Callable[[], None] | None = None,
        action_text: str | None = None,
        on_action_click: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("V5ActionCard")
        self.setClickEnabled(False)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(110)
        self.action_button: PrimaryPushButton | None = None
        self._glow_pos = QPointF(0.5, 0.5)
        self._hover_strength = 0.0
        self._target_hover_strength = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick_hover)

        root = QHBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(12)

        icon_widget = IconWidget(icon, self)
        icon_widget.setFixedSize(26, 26)
        root.addWidget(icon_widget, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(4)

        title_label = BodyLabel(title, self)
        title_label.setObjectName("V5ActionTitle")
        text_col.addWidget(title_label)

        desc_label = CaptionLabel(description, self)
        desc_label.setObjectName("V5ActionDesc")
        desc_label.setWordWrap(True)
        text_col.addWidget(desc_label)
        root.addLayout(text_col, 1)

        if action_text:
            self.action_button = PrimaryPushButton(action_text, self)
            self.action_button.setFixedHeight(34)
            if on_action_click is not None:
                self.action_button.clicked.connect(on_action_click)
            root.addWidget(self.action_button, 0, Qt.AlignmentFlag.AlignVCenter)

        arrow = BodyLabel("›", self)
        arrow.setObjectName("V5ActionArrow")
        root.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)

        if on_click is not None:
            self.clicked.connect(on_click)

    def mouseMoveEvent(self, e) -> None:
        rect = self.rect()
        if rect.width() > 0 and rect.height() > 0:
            self._glow_pos = QPointF(
                e.position().x() / rect.width(),
                e.position().y() / rect.height(),
            )
        self._target_hover_strength = 1.0
        if not self._timer.isActive():
            self._timer.start()
        super().mouseMoveEvent(e)

    def enterEvent(self, e) -> None:
        self._target_hover_strength = 1.0
        if not self._timer.isActive():
            self._timer.start()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._target_hover_strength = 0.0
        if not self._timer.isActive():
            self._timer.start()
        super().leaveEvent(e)

    def _tick_hover(self) -> None:
        self._hover_strength += (
            self._target_hover_strength - self._hover_strength
        ) * 0.18
        if abs(self._hover_strength - self._target_hover_strength) < 0.01:
            self._hover_strength = self._target_hover_strength
            self._timer.stop()
        self.update()

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        if self._hover_strength <= 0.01:
            return

        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)
        painter.setClipPath(path)

        glow = QRadialGradient(
            QPointF(
                rect.left() + rect.width() * self._glow_pos.x(),
                rect.top() + rect.height() * self._glow_pos.y(),
            ),
            max(rect.width(), rect.height()) * 0.72,
        )
        glow.setColorAt(0.0, QColor(255, 255, 255, int(70 * self._hover_strength)))
        glow.setColorAt(0.46, QColor(128, 178, 255, int(34 * self._hover_strength)))
        glow.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillPath(path, glow)

        painter.setClipping(False)
        painter.setPen(QPen(QColor(255, 255, 255, int(72 * self._hover_strength)), 1))
        painter.drawRoundedRect(rect, 12, 12)
        painter.end()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            if self.action_button is not None:
                child = self.childAt(e.position().toPoint())
                if child is self.action_button or (
                    child is not None and self.action_button.isAncestorOf(child)
                ):
                    super().mousePressEvent(e)
                    return
            self.clicked.emit()
            e.accept()
            return
        super().mousePressEvent(e)


class DashboardActions(QGridLayout):
    def __init__(
        self, *, open_task, start_task, open_monitor, open_schedule, open_setting
    ):
        super().__init__()
        self.setHorizontalSpacing(14)
        self.setVerticalSpacing(14)

        cards = [
            (
                FIF.CHECKBOX,
                QCoreApplication.translate("DashboardInterface", "Tasks"),
                QCoreApplication.translate(
                    "DashboardInterface", "Configure and execute automation tasks"
                ),
                open_task,
                QCoreApplication.translate("DashboardInterface", "Start"),
                start_task,
            ),
            (
                FIF.PROJECTOR,
                QCoreApplication.translate("DashboardInterface", "Monitor"),
                QCoreApplication.translate(
                    "DashboardInterface", "View real-time frames and runtime status"
                ),
                open_monitor,
                None,
                None,
            ),
            (
                FIF.CALENDAR,
                QCoreApplication.translate("DashboardInterface", "Schedule"),
                QCoreApplication.translate(
                    "DashboardInterface", "Configure scheduled runs and force start"
                ),
                open_schedule,
                None,
                None,
            ),
            (
                FIF.SETTING,
                QCoreApplication.translate("DashboardInterface", "Settings"),
                QCoreApplication.translate(
                    "DashboardInterface", "Theme, update, and resource management"
                ),
                open_setting,
                None,
                None,
            ),
        ]

        for i, (icon, title, desc, callback, action_text, action_callback) in enumerate(
            cards
        ):
            card = _ActionCard(
                icon=icon,
                title=title,
                description=desc,
                on_click=callback,
                action_text=action_text,
                on_action_click=action_callback,
            )
            self.addWidget(card, i // 2, i % 2)

            if action_text:
                self.start_button = card.action_button
