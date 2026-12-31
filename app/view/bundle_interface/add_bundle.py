from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QSizePolicy, QVBoxLayout
from qfluentwidgets import (
    BodyLabel,
    LineEdit,
    SubtitleLabel,
    ToolButton,
)
from qfluentwidgets import FluentIcon as FIF

from app.common.signal_bus import signalBus
from app.widget.dialogs import MessageBoxBase


class AddBundleDialog(MessageBoxBase):
    """添加 Bundle 对话框"""

    imported = Signal(str)

    def __init__(self, catalog, parent):
        super().__init__(parent)
        self.catalog = catalog
        self._token = ""
        catalog.import_finished.connect(self._finish)
        self.setWindowTitle(self.tr("Add Resource Bundle"))
        self.widget.setMinimumWidth(420)
        self.widget.setMinimumHeight(200)

        self.titleLabel = SubtitleLabel(self.tr("Add Resource Bundle"), self)
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addSpacing(8)

        # 资源名称
        self.name_layout = QVBoxLayout()
        self.name_label = BodyLabel(self.tr("Bundle Name:"), self)
        self.name_edit = LineEdit(self)
        self.name_edit.setPlaceholderText(self.tr("Enter the name of the bundle"))
        self.name_edit.setClearButtonEnabled(True)
        self.name_layout.addWidget(self.name_label)
        self.name_layout.addWidget(self.name_edit)

        # 资源路径 + 选择按钮
        self.path_layout = QHBoxLayout()
        self.path_label = BodyLabel(self.tr("Interface File:"), self)
        self.path_edit = LineEdit(self)
        self.path_edit.setPlaceholderText(
            self.tr("Select interface.json or interface.jsonc file")
        )
        self.path_edit.setClearButtonEnabled(True)
        self.path_button = ToolButton(FIF.DOCUMENT, self)
        self.path_button.setSizePolicy(
            QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed
        )
        self.path_button.clicked.connect(self._choose_bundle_source)

        self.path_layout.addWidget(self.path_edit)
        self.path_layout.addWidget(self.path_button)

        # 名称行：标签+输入框
        self.viewLayout.addLayout(self.name_layout)
        self.viewLayout.addSpacing(4)
        # 路径行：标签+输入框+按钮
        self.viewLayout.addWidget(self.path_label)
        self.viewLayout.addLayout(self.path_layout)

        self.yesButton.setText(self.tr("Confirm"))
        self.cancelButton.setText(self.tr("Cancel"))
        # 先断开可能的默认连接，再连接我们的处理方法

    def _choose_bundle_source(self) -> None:
        """选择 interface.json 文件。"""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Choose Interface File"),
            "./",
            self.tr("Interface Files (interface.json interface.jsonc)")
            + ";;"
            + self.tr("JSON Files (*.json *.jsonc)")
            + ";;"
            + self.tr("All Files (*)"),
        )
        if not file_path:
            return

        p = Path(file_path)

        # 只接受 interface.json 或 interface.jsonc 文件
        if p.is_file() and p.name.lower() in ("interface.json", "interface.jsonc"):
            self.path_edit.setText(str(p))
            # 读取 interface.json 的 name 字段以预填 bundle 名称
            if not self.name_edit.text().strip():
                try:
                    self.name_edit.setText(self.catalog.source_name(p))
                except (OSError, ValueError, RuntimeError) as exc:
                    signalBus.info_bar_requested.emit("warning", str(exc))
        else:
            signalBus.info_bar_requested.emit(
                "warning",
                self.tr("Please select interface.json or interface.jsonc file"),
            )

    def validate(self):
        if self._token:
            return False
        file = self.path_edit.text().strip()
        if not file:
            signalBus.info_bar_requested.emit(
                "warning", self.tr("Interface file path cannot be empty")
            )
            return False
        try:
            self._token = self.catalog.submit_import(file, self.name_edit.text())
        except RuntimeError as exc:
            signalBus.info_bar_requested.emit("warning", str(exc))
            return False
        for control in (
            self.yesButton,
            self.name_edit,
            self.path_edit,
            self.path_button,
        ):
            control.setEnabled(False)
        self.yesButton.setText(self.tr("Importing..."))
        return False

    def done(self, code):
        # QFluentWidgets emits rejected only *after* its fade-out animation.
        if code == self.DialogCode.Rejected:
            self.catalog.cancel_import(self._token)
            self._token = ""
        super().done(code)

    def _finish(self, token, key, error):
        if token != self._token:
            return
        self._token = ""
        if key:
            self.imported.emit(key)
            self.accept()
            return
        for control in (
            self.yesButton,
            self.name_edit,
            self.path_edit,
            self.path_button,
        ):
            control.setEnabled(True)
        self.yesButton.setText(self.tr("Confirm"))
        signalBus.info_bar_requested.emit(
            "error", error or self.tr("Failed to update bundle path")
        )
