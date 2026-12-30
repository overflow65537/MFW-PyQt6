"""Own the tutorial sequence and the active configuration's controller hint."""

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPoint,
    QRect,
    QRectF,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget
from qfluentwidgets import BodyLabel

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.utils.logger import logger


class TutorialHighlightOverlay(QWidget):
    """覆盖层：突出显示目标控件并附加文字说明。"""

    closed = Signal()

    _HOLE_MARGIN = 6
    _LABEL_MAX_WIDTH = 300

    def __init__(self, parent, target_widget):
        super().__init__(parent)
        self._target_widget = target_widget
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        parent.installEventFilter(self)
        target_widget.installEventFilter(self)
        target_widget.destroyed.connect(self._target_removed)
        self._highlight_rect = QRect()
        self._instruction_label = BodyLabel(self)
        self._instruction_label.setWordWrap(True)
        self._instruction_label.setStyleSheet(
            "color: white; background: transparent; font-size: 12px;"
        )
        self._instruction_label.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self._instruction_label.setMargin(4)
        self._instruction_label.setMaximumWidth(self._LABEL_MAX_WIDTH)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowFlags(Qt.WindowType.Widget | Qt.WindowType.FramelessWindowHint)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _target_removed(self):
        self._target_widget = None
        self.close()

    def eventFilter(self, watched, event):
        if event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Move,
            QEvent.Type.LayoutRequest,
        ):
            if watched is self.parentWidget():
                self.resize(watched.size())
            if self.isVisible():
                self._update_geometry()
        return False

    def set_message(self, message: str):
        self._instruction_label.setText(message)

    def showEvent(self, event):
        parent = self.parentWidget()
        if parent:
            self.resize(parent.size())
        self.raise_()
        self._update_geometry()
        super().showEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_geometry()

    def _update_geometry(self):
        if not self._target_widget or not self._target_widget.isVisible():
            self._highlight_rect = QRect()
            self._instruction_label.hide()
            self.update()
            return

        global_top_left = self._target_widget.mapToGlobal(QPoint(0, 0))
        top_left = self.mapFromGlobal(global_top_left)
        highlight = QRect(top_left, self._target_widget.size())
        highlight = highlight.adjusted(
            -self._HOLE_MARGIN,
            -self._HOLE_MARGIN,
            self._HOLE_MARGIN,
            self._HOLE_MARGIN,
        )
        self._highlight_rect = highlight
        label_width = min(self._LABEL_MAX_WIDTH, max(highlight.width(), 220))
        label_height = self._instruction_label.sizeHint().height()

        label_x = max(8, min(highlight.left(), self.width() - label_width - 8))
        label_y = highlight.bottom() + 10
        if label_y + label_height > self.height() - 8:
            label_y = highlight.top() - 10 - label_height
        label_y = max(8, label_y)

        self._instruction_label.setGeometry(label_x, label_y, label_width, label_height)
        self._instruction_label.show()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.OddEvenFill)
        path.addRect(QRectF(self.rect()))
        if self._highlight_rect.isValid():
            path.addRoundedRect(QRectF(self._highlight_rect), 8, 8)
        painter.fillPath(path, QColor(0, 0, 0, 160))
        if self._highlight_rect.isValid():
            painter.setPen(QPen(QColor(255, 255, 255, 200), 2))
            painter.drawRoundedRect(self._highlight_rect, 8, 8)
        painter.end()

    def mousePressEvent(self, event):
        self.close()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        if self.parentWidget():
            self.parentWidget().removeEventFilter(self)
        if self._target_widget:
            self._target_widget.removeEventFilter(self)
        self.closed.emit()
        super().closeEvent(event)


class _ControllerHints(QObject):
    def __init__(self, tutorial, events):
        super().__init__(tutorial)
        self.tutorial = tutorial
        self.connection = events.controller_setup_hint_requested.connect(self.received)

    @Slot(dict)
    def received(self, payload):
        if self is self.tutorial.hints:
            self.tutorial.request_hint(payload)

    def detach(self):
        QObject.disconnect(self.connection)
        self.deleteLater()


class Tutorial(QObject):
    def __init__(self, window, routes, runtime, signals):
        super().__init__(window)
        self.window = window
        self.routes = routes
        self.runtime = runtime
        self.overlay = None
        self.hint_overlay = None
        self._steps = ()
        self._shown = False
        self._closed = False
        self._pending = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._present)
        self._hint_timer = QTimer(self)
        self._hint_timer.setSingleShot(True)
        self._hint_timer.timeout.connect(self._show_hint)
        self.hints = None
        signals.active_runtime_changed.connect(self.bind)
        routes.visited.connect(self._visit)
        signalBus.tutorial_replay_requested.connect(self.replay)
        self.bind()

    @Slot()
    def bind(self):
        self._hint_timer.stop()
        self._dismiss_hint()
        if self.hints:
            previous, self.hints = self.hints, None
            previous.detach()
        if not self._closed:
            self.hints = _ControllerHints(self, self.runtime.events)

    def steps(self):
        return (
            (
                "task",
                "main",
                self.tr(
                    "This is the Task page. Here you can manage configurations, "
                    "set up tasks, and start runs."
                ),
            ),
            (
                "task",
                "config",
                self.tr(
                    "This is the configuration area. Each configuration maps to different task sets."
                ),
            ),
            (
                "task",
                "tasks",
                self.tr(
                    "This is the task area. Set the controller and resource configurations first; aside from those two, every task can be dragged to reorder before running."
                ),
            ),
            (
                "task",
                "archive",
                self.tr(
                    "When you encounter issues while running, click this button and send the generated log zip file in the report folder to the developers."
                ),
            ),
            (
                "monitor",
                "main",
                self.tr(
                    "This is the Monitor page. It displays live footage once tasks are running."
                ),
            ),
            (
                "schedule",
                "main",
                self.tr(
                    "This is the Schedule page. Create timed triggers to run configurations automatically."
                ),
            ),
        )

    def _visit(self):
        if self._pending and self.routes.is_current("task"):
            self._pending = False
            self.start()

    def start(self):
        if (
            not self._closed
            and not self._steps
            and not cfg.get(cfg.special_task_tutorial_shown)
        ):
            self.replay()

    @Slot()
    def replay(self):
        if self._closed:
            return
        self._dismiss()
        self._pending = False
        self._steps = self.steps()
        self._index = 0
        self._shown = False
        self._next()

    def _next(self):
        if self._index == len(self._steps):
            self._steps = ()
            if self._shown:
                self.routes.open("task")
                if not cfg.get(cfg.special_task_tutorial_shown):
                    cfg.set(cfg.special_task_tutorial_shown, True)
            elif not cfg.get(cfg.special_task_tutorial_shown):
                self._pending = True
            return
        page = self._steps[self._index][0]
        switch = not self.routes.is_current(page)
        if switch:
            self.routes.open(page)
        self._timer.start(500 if switch else 0)

    def _present(self):
        if self._closed or not self._steps:
            return
        page, key, message = self._steps[self._index]
        target = self.routes.tutorial_anchor(page, key)
        if not target or not target.isVisible():
            logger.debug("教程目标不可见 %s %s", page, key)
            self._advance()
            return
        self.overlay = TutorialHighlightOverlay(self.window, target)
        self.overlay.set_message(message)
        self.overlay.closed.connect(self._advance)
        self.overlay.show()
        self._shown = True

    def _advance(self):
        self.overlay = None
        self._index += 1
        self._next()

    def _dismiss(self):
        self._timer.stop()
        if self.overlay:
            self.overlay.closed.disconnect(self._advance)
            self.overlay.close()
            self.overlay = None

    def hint_message(self, payload: dict) -> str:
        controller_name = str(
            payload.get("controller_display_name")
            or payload.get("controller_name", "")
            or ""
        ).strip()
        if not controller_name:
            controller_name = self.tr("(empty)")

        supported = payload.get("supported_controllers", [])
        if isinstance(supported, str):
            supported_names = [supported.strip()] if supported.strip() else []
        elif isinstance(supported, list):
            supported_names = [
                str(item or "").strip() for item in supported if str(item or "").strip()
            ]
        else:
            supported_names = []
        supported_text = (
            ", ".join(supported_names) if supported_names else self.tr("(none)")
        )

        return self.tr(
            "Controller information is missing. Verify that {controller} is the expected controller.\nSupported controllers in the current resource: {controllers}"
        ).format(
            controller=controller_name,
            controllers=supported_text,
        )

    def request_hint(self, payload):
        self.routes.open("task")
        self._hint_payload = dict(payload)
        self._hint_timer.start(120)

    def _show_hint(self):
        if self._closed or not self.routes.is_current("task"):
            return
        target = self.routes.tutorial_anchor("task", "controller")
        if target and target.isVisible():
            self._dismiss_hint()
            self.hint_overlay = TutorialHighlightOverlay(self.window, target)
            self.hint_overlay.set_message(self.hint_message(self._hint_payload))
            self.hint_overlay.closed.connect(self._hint_closed)
            self.hint_overlay.show()

    def _hint_closed(self):
        self.hint_overlay = None

    def _dismiss_hint(self):
        if self.hint_overlay:
            self.hint_overlay.close()
            self.hint_overlay = None

    def shutdown(self):
        self._closed = True
        self._dismiss()
        self.bind()
