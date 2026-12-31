"""Manual checks available only through the --dev startup option."""

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import PlainTextEdit

from app.common.signal_bus import signalBus
from app.presentation.task.logs import RuntimeLogBinding
from app.widget.visual import PanelGroup, PrimaryAction, SectionTitle


class TestInterface(QWidget):
    def __init__(self, services, *, controls, replay, parent=None):
        super().__init__(parent)
        self.setObjectName("TestInterface")
        self.controls = controls
        self.configs = services.configs
        self.tasks = services.tasks
        self.select = services.select_config
        self.target = self.tasks.target
        self._init_ui()
        self.replay_button.clicked.connect(replay)
        self.switch_button.clicked.connect(self._switch)
        self.run_button.clicked.connect(self._start)
        self.restart_button.clicked.connect(self._restart)
        services.view_signals.config_changed.connect(self._bind_target)
        controls.changed.connect(self._show_permissions)
        self._bind_target()

        self.logs = RuntimeLogBinding(services.runtime, services.view_signals, self)
        self.logs.reset.connect(self._replace_logs)
        self.logs.added.connect(self._append_log)
        self.logs.bind()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        self.header = SectionTitle(self)
        self.header.setStyleSheet("font-weight: 600; font-size: 18px;")
        layout.addWidget(self.header)
        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        self.switch_button = PrimaryAction(self.tr("Switch configuration"))
        self.run_button = PrimaryAction(self.tr("Start"))
        self.restart_button = PrimaryAction(self.tr("Restart task flow"))
        self.replay_button = PrimaryAction(self.tr("Replay tutorial"))
        self.switch_button.role = self.replay_button.role = "secondary"
        self.restart_button.role = "restart"
        for button in (
            self.switch_button,
            self.run_button,
            self.restart_button,
            self.replay_button,
        ):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        self.log_view = PlainTextEdit(self)
        PanelGroup(self, {self.log_view: 5})
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(500)
        self.log_view.setPlaceholderText(self.tr("Runtime logs"))
        self.log_view.setMinimumHeight(240)
        layout.addWidget(self.log_view)

    @Slot()
    def _bind_target(self):
        self.target = self.tasks.target
        self.header.setText(
            self.tr("Test configuration {0}").format(self.target.config_id)
        )
        self._show_permissions(self.controls.state)

    def _show_permissions(self, state):
        bound = (
            self.target == self.tasks.target
            and self.target.config_id == state.config_id
        )
        self.switch_button.setEnabled(bound and state.can_manage_configs)
        self.run_button.setEnabled(bound and state.enabled and state.action == "start")
        self.restart_button.setEnabled(bound and state.enabled)

    def _switch(self):
        self.controls.refresh()
        if self.target != self.tasks.target or not self.switch_button.isEnabled():
            return
        keys = [c["item_id"] for c in self.configs.list_configs() if c.get("item_id")]
        key = self.target.config_id
        if key not in keys or len(keys) < 2:
            signalBus.info_bar_requested.emit(
                "warning", self.tr("No other configuration available.")
            )
            return
        target = keys[(keys.index(key) + 1) % len(keys)]
        if not self.select(target):
            signalBus.info_bar_requested.emit(
                "warning", self.tr("Could not switch to {0}.").format(target)
            )

    def _start(self):
        if self.target == self.tasks.target:
            self.controls.start(self.target)

    def _restart(self):
        if self.target == self.tasks.target:
            self.controls.restart(self.target)

    def _replace_logs(self, entries):
        self.log_view.setPlainText("\n".join(f"[{e.level}] {e.text}" for e in entries))
        self._scroll()

    def _append_log(self, entry):
        self.log_view.appendPlainText(f"[{entry.level}] {entry.text}")
        self._scroll()

    def _scroll(self):
        bar = self.log_view.verticalScrollBar()
        bar.setValue(bar.maximum())
