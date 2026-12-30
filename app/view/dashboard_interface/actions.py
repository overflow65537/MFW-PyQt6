from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QEvent, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import BodyLabel, CaptionLabel
from qfluentwidgets import FluentIcon as FIF

from app.widget.motion import PRESS_MS, Transition
from app.widget.visual import (
    CAPTION,
    SECONDARY,
    TEXT,
    PanelCard,
    PrimaryAction,
    SectionIcon,
    accent,
    alpha,
)


class _ActionCard(PanelCard):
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
        self.setBorderRadius(8)
        self.setClickEnabled(False)
        self.setMouseTracking(True)
        self._clickable = on_click is not None
        if self._clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(110)
        self.action_button: PrimaryAction | None = None
        self.feedback = Transition(self)

        root = QHBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(12)

        icon_widget = SectionIcon(icon, self)
        icon_widget.setFixedSize(26, 26)
        root.addWidget(icon_widget, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(4)

        title_label = BodyLabel(title, self)
        title_label.setObjectName("V5ActionTitle")
        title_label.setTextColor(*TEXT)
        text_col.addWidget(title_label)

        desc_label = CaptionLabel(description, self)
        desc_label.setObjectName("V5ActionDesc")
        desc_label.setWordWrap(True)
        desc_label.setTextColor(*SECONDARY)
        text_col.addWidget(desc_label)
        root.addLayout(text_col, 1)

        if action_text:
            self.action_button = PrimaryAction(action_text, self)
            self.action_button.installEventFilter(self)
            self.action_button.setFixedHeight(34)
            if on_action_click is not None:
                self.action_button.clicked.connect(on_action_click)
            root.addWidget(self.action_button, 0, Qt.AlignmentFlag.AlignVCenter)

        arrow = BodyLabel("›", self)
        arrow.setObjectName("V5ActionArrow")
        arrow.setTextColor(*CAPTION)
        root.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)

        if on_click is not None:
            self.clicked.connect(on_click)

    def eventFilter(self, obj, event):
        if obj is getattr(self, "action_button", None) and self._clickable:
            if event.type() == QEvent.Type.Enter:
                self.feedback.to(0)
            elif event.type() == QEvent.Type.Leave and self.underMouse():
                self.feedback.to(1)
        return super().eventFilter(obj, event)

    def enterEvent(self, event):
        if self._clickable and self.isEnabled():
            self.feedback.to(1)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.feedback.to(0)
        super().leaveEvent(event)

    def hideEvent(self, event):
        self.feedback.to(0, start=0)
        super().hideEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        level = self.feedback.value
        if level > 0 and self.isEnabled():
            ink = accent()
            rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(QPen(alpha(ink, 0.28 * level), 1))
                painter.setBrush(alpha(ink, 0.046 * level))
                painter.drawRoundedRect(
                    rect, self.getBorderRadius(), self.getBorderRadius()
                )

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self._clickable:
            if self.action_button is not None:
                child = self.childAt(e.position().toPoint())
                if child is self.action_button or (
                    child is not None and self.action_button.isAncestorOf(child)
                ):
                    super().mousePressEvent(e)
                    return
            self.feedback.to(2, PRESS_MS)
            self.clicked.emit()
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, event):
        # The card already navigated on press. CardWidget would emit clicked again.
        self.feedback.to(float(self._clickable and self.underMouse()), PRESS_MS)
        event.accept()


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
