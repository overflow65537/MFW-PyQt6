"""Modeless restart choice. The desktop decides what happens after the answer."""

from PySide6.QtCore import QObject, QTimer, Slot
from PySide6.QtWidgets import QDialog
from qfluentwidgets import BodyLabel

from app.widget.dialogs import MessageBoxBase


class RestartDialog(QObject):
    def __init__(self, window, startup):
        super().__init__(window)
        self.startup = startup
        self.dialog = None
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)
        self.startup.prompt_requested.connect(self.show)

    @Slot(object)
    def show(self, prompt):
        self.close()
        self.prompt = prompt
        self.dialog = dialog = MessageBoxBase(self.parent())
        dialog.widget.setMinimumWidth(420)
        dialog.yesButton.setText(self.tr("Update now"))
        dialog.cancelButton.setText(self.tr("Later"))
        title = BodyLabel(self.tr("Restart required to update"), dialog)
        title.setStyleSheet("font-weight: 600;")
        description = BodyLabel(
            self.tr(
                "Found a downloaded update package. Do you want to launch the updater now?"
            ),
            dialog,
        )
        description.setWordWrap(True)
        dialog.viewLayout.addWidget(title)
        dialog.viewLayout.addWidget(description)
        self.countdown = BodyLabel("", dialog)
        if prompt.auto_accept:
            dialog.viewLayout.addWidget(self.countdown)
            self.remaining = 10
            self._render()
            self.timer.start()
        dialog.cancelButton.clicked.connect(self.timer.stop)
        dialog.yesButton.clicked.connect(self.timer.stop)
        dialog.finished.connect(self._answer)
        dialog.open()

    def _render(self):
        self.countdown.setText(
            self.tr("Auto updating in %1 s").replace("%1", str(self.remaining))
        )

    def _tick(self):
        if self.dialog is None or not self.dialog.isVisible():
            self.timer.stop()
            return
        self.remaining -= 1
        if self.remaining:
            self._render()
        else:
            self.timer.stop()
            self.dialog.accept()

    @Slot(int)
    def _answer(self, code):
        if self.dialog and self.dialog is self.sender():
            self.close()
            self.startup.answer(self.prompt.key, code == QDialog.DialogCode.Accepted)

    def close(self):
        self.timer.stop()
        if self.dialog is not None:
            self.dialog.hide()
            self.dialog.deleteLater()
            self.dialog = None
