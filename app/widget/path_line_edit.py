"""带浏览按钮的路径输入控件。"""

import sys

from PySide6.QtCore import QCoreApplication, Signal, Slot
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QWidget
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import LineEdit, ToolButton

from app.common.fluent_tooltip import apply_fluent_tooltip


def _default_file_filter() -> str:
    if sys.platform == "win32":
        return "Executable (*.exe);;All Files (*.*)"
    return "All Files (*)"


class PathLineEdit(QWidget):
    """One blockable change signal for both manual edits and file selection."""

    textChanged = Signal(str)

    def __init__(self, parent=None, file_filter: str | None = None, *, directory=False):
        super().__init__(parent)
        self.directory = directory
        self.file_filter = (
            file_filter if file_filter is not None else _default_file_filter()
        )
        self._picker: QFileDialog | None = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)

        self.line_edit = LineEdit(self)
        self.line_edit.textChanged.connect(self.textChanged)
        layout.addWidget(self.line_edit, stretch=1)
        self.browse_button = ToolButton(FIF.FOLDER, self)
        self.browse_button.setFixedWidth(35)
        self.browse_button.clicked.connect(self._browse)
        layout.addWidget(self.browse_button)
        self.setFocusProxy(self.line_edit)

    def _browse(self):
        if self._picker is not None:
            self._picker.raise_()
            return
        title = (
            QCoreApplication.translate("PIOptionInput", "Select Folder")
            if self.directory else self.tr("Select File")
        )
        try:
            dialog = QFileDialog(self, title, self.text(), self.file_filter)
            mode = QFileDialog.FileMode.Directory if self.directory else QFileDialog.FileMode.ExistingFile
            dialog.setFileMode(mode)
            dialog.fileSelected.connect(self._picked)
            dialog.finished.connect(self._finished)
            dialog.finished.connect(dialog.deleteLater)
            self._picker = dialog
            dialog.open()
        except (RuntimeError, OSError):
            # Text editing remains available when the platform has no picker.
            self._picker = None
            self.browse_button.hide()

    @Slot(str)
    def _picked(self, path):
        if path and self.sender() is self._picker and self.isEnabled():
            self._picker = None
            self.line_edit.setText(path)

    @Slot(int)
    def _finished(self, _result):
        if self.sender() is self._picker:
            self._picker = None

    def text(self) -> str:
        return self.line_edit.text()

    def setText(self, text: str):
        # A model refresh also invalidates a picker opened for the previous binding.
        if self._picker is not None:
            dialog, self._picker = self._picker, None
            dialog.reject()
            dialog.deleteLater()
        self.line_edit.setText(text)

    def setPlaceholderText(self, text: str):
        self.line_edit.setPlaceholderText(text)

    def setObjectName(self, name: str):
        super().setObjectName(name)
        self.line_edit.setObjectName(f"{name}_inner")

    def setToolTip(self, tooltip: str):
        apply_fluent_tooltip(self.line_edit, tooltip)

    def setFileFilter(self, file_filter: str):
        self.file_filter = file_filter
