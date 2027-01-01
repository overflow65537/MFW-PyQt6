from PySide6.QtCore import QTimer
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import QWidget

from app.common.constants import _CONTROLLER_
from app.common.signal_bus import signalBus
from app.view.task_interface.task_interface_ui import UI_TaskInterface


class TaskInterface(UI_TaskInterface, QWidget):
    def __init__(self, service_coordinator=None, preview_feed=None, parent=None):
        QWidget.__init__(self, parent=parent)
        UI_TaskInterface.__init__(
            self,
            service_coordinator=service_coordinator,
            preview_feed=preview_feed,
            parent=parent,
        )
        self.setupUi(self)
        self.service_coordinator = service_coordinator

        self.task_info.set_title(self.tr("Task Information"))
        self.config_selection.set_title(self.tr("Configuration Selection"))

        self._switching = False
        self.config_selection.task_list.switching.connect(self._on_switching)
        self.run_controls.changed.connect(self._render_run_controls)
        self.run_controls.rejected.connect(self._show_run_error)
        self.start_bar.run_button.clicked.connect(self.run_controls.click)
        self.task_info.task_list.run_requested.connect(self.run_controls.start)
        self.destroyed.connect(self.run_controls.unbind)
        self.run_controls.bind()

        self._restore_layout_timer = QTimer(self)
        self._restore_layout_timer.setSingleShot(True)
        self._restore_layout_timer.timeout.connect(self._restore_panel_layout)

        signalBus.task_interface_layout_reset_requested.connect(
            self.main_splitter.reset_saved_layout
        )

    def _restore_panel_layout(self) -> None:
        if not self.isVisible():
            return
        if not self.main_splitter.restore_layout_from_config():
            self.main_splitter.apply_default_layout()

    def _run_reason(self, reason: str) -> str:
        if reason == "restart_required":
            return self.tr(
                "Cleanup failed. Restart the application to use this configuration again."
            )
        if reason == "single_instance":
            return self.tr("Stop the running configuration first.")
        if reason == "task_missing":
            return self.tr("Task not found")
        if reason == "missing":
            return self.tr("Configuration not found")
        if reason == "running":
            return self.tr("Task flow is already running")
        if reason == "closing":
            return self.tr("The application is closing.")
        if reason == "migrating":
            return self.tr("Resources are being migrated.")
        if reason in ("pending", "finishing", ""):
            return ""
        return self.tr("Failed to start task flow")

    def _show_run_error(self, config_id, reason):
        signalBus.info_bar_requested.emit(
            "warning", f"[{config_id}] {self._run_reason(reason)}"
        )

    def _on_switching(self, pending):
        self._switching = pending
        self._render_run_controls(self.run_controls.refresh())

    def _render_run_controls(self, state):
        button = self.start_bar.run_button
        stop = state.action == "stop"
        button.show_action(self.tr("Stop") if stop else self.tr("Start"), stop)
        button.setEnabled(state.enabled and (stop or not self._switching))
        button.setToolTip(self._run_reason(state.reason))
        editable = state.editable and not self._switching
        self._set_task_list_editable(editable, not stop and button.isEnabled())
        self.option_panel.set_editable(editable)
        self.config_selection.render_permissions(state)

    def _set_task_list_editable(self, enabled: bool, can_start: bool):
        self.task_info.task_list.set_editable(enabled, can_start)
        for button in (
            self.task_info.add_button,
            self.task_info.delete_button,
            self.task_info.select_all_button,
            self.task_info.deselect_all_button,
        ):
            button.setEnabled(enabled)

    def showEvent(self, event: QShowEvent):
        super().showEvent(event)
        self._restore_layout_timer.stop()
        self._restore_layout_timer.start(0)
        self.run_controls.refresh()

    def hideEvent(self, event: QHideEvent):
        self._restore_layout_timer.stop()
        if hasattr(self, "main_splitter"):
            self.main_splitter.save_layout_to_config()
        super().hideEvent(event)

    def snapshot_log_images(self):
        return self.service_coordinator.runtime.logs.snapshot_images()

    def tutorial_anchor(self, key):
        if key == "controller":
            row = self.task_info.task_list.select_item(_CONTROLLER_)
            return row if row and row.isVisible() else self.task_info
        return {
            "main": self.main_splitter,
            "config": self.config_selection,
            "tasks": self.task_info,
            "archive": self.log_output_widget.generate_log_zip_button,
        }.get(key)
