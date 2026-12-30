"""Schedule editor. The desktop owns registration, feedback and in-flight work."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, PushButton, ScrollArea

from app.common.signal_bus import signalBus
from app.presentation.schedule import ScheduleViewModel
from app.view.schedule_interface.form import ScheduleForm
from app.view.schedule_interface.listing import ScheduleList


class ScheduleInterface(QWidget):
    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.setObjectName("ScheduleInterface")
        self.api = services.schedules
        self.model = ScheduleViewModel(
            services.configs, self.api, services.view_signals, self
        )
        self._setup_ui()
        self.model.configurations.connect(self.form.configure)
        self.model.rows.connect(self.listing.display)
        self.model.invalid.connect(self._warning)
        self.form.add_button.clicked.connect(self._add)
        self.listing.toggle.connect(self.api.set_schedule_enabled)
        self.listing.remove.connect(self.api.remove_schedule)
        self.retry.clicked.connect(self.api.ensure_loaded)
        self.api.status_changed.connect(self._update_status)
        self.model.refresh_configs()
        self._update_status()

    def _setup_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        self.scroll_area = ScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setStyleSheet("background: transparent; border: none;")

        self.scroll_content = QWidget()
        self.scroll_content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.scroll_content.setStyleSheet("background: transparent;")
        self.scroll_layout = QVBoxLayout(self.scroll_content)
        self.scroll_layout.setContentsMargins(24, 24, 24, 24)
        self.scroll_layout.setSpacing(16)
        self.scroll_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.form = ScheduleForm(self.api.supports_disabled)
        self.listing = ScheduleList(self.api.supports_disabled)
        self.progress = BodyLabel(self.tr("Waiting for the system scheduler…"))
        self.retry = PushButton(self.tr("Reload schedules"))
        for widget in (self.form, self.progress, self.retry, self.listing):
            self.scroll_layout.addWidget(widget)
        self.scroll_area.setWidget(self.scroll_content)
        main_layout.addWidget(self.scroll_area)

    def showEvent(self, event):
        super().showEvent(event)
        self.model.refresh_configs()
        if not self.api.loaded:
            QTimer.singleShot(0, self, self.api.ensure_loaded)

    def _update_status(self):
        ready = self.api.loaded and not self.api.busy
        if not self.api.busy:
            self.listing.pending_id = None
        self.form.add_button.setEnabled(ready)
        self.listing.setEnabled(ready)
        self.listing.setVisible(self.api.loaded)
        self.progress.setVisible(self.api.busy)
        self.retry.setVisible(not self.api.loaded and not self.api.busy)

    def _add(self):
        try:
            draft = self.form.draft()
        except ValueError:
            self._warning(self.tr("Please choose a valid date and time."))
            return
        self.listing.pending_id = self.model.submit(draft)

    def _warning(self, text):
        signalBus.info_bar_requested.emit("warning", text)

    def tutorial_anchor(self, key):
        return self.scroll_content if key == "main" else None
