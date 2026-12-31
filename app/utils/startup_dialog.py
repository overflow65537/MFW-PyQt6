#   This file is part of MFW-ChainFlow Assistant.

#   MFW-ChainFlow Assistant is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as published
#   by the Free Software Foundation, either version 3 of the License,
#   or (at your option) any later version.

#   MFW-ChainFlow Assistant is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty
#   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See
#   the GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with MFW-ChainFlow Assistant. If not, see <https://www.gnu.org/licenses/agpl-3.0.html>.

#   Contact: err.overflow@gmail.com
#   Copyright (C) 2024-2025  MFW-ChainFlow Assistant. All rights reserved.

"""
MFW-ChainFlow Assistant
启动阶段通用弹窗模块
作者: overflow65537
"""

import sys
import traceback
from contextlib import contextmanager
from dataclasses import dataclass

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    PrimaryPushButton,
    PushButton,
    SubtitleLabel,
    TextEdit,
)

from app.widget.dialogs import MessageBoxBase


@dataclass(frozen=True, slots=True)
class DialogButton:
    text: str
    is_primary: bool = False


class StartupDialog(MessageBoxBase):
    """A Fluent dialog that only records which action the user chose."""

    def __init__(self, parent, title, content, buttons, detail=""):
        super().__init__(parent)
        self.clicked_button = None
        self.buttonGroup.hide()
        layout = QVBoxLayout()
        layout.setSpacing(12)
        for text, label_type in ((title, SubtitleLabel), (content, BodyLabel)):
            if text:
                label = label_type(text, self)
                label.setWordWrap(True)
                layout.addWidget(label)

        if detail:
            details = TextEdit(self)
            details.setPlainText(detail)
            details.setReadOnly(True)
            details.setMinimumHeight(150)
            details.setMaximumHeight(300)
            layout.addWidget(details)

        if buttons:
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addStretch()
            for action in buttons:
                button_type = PrimaryPushButton if action.is_primary else PushButton
                button = button_type(action.text, self)
                button.clicked.connect(
                    lambda checked=False, item=action: self._choose(item)
                )
                row.addWidget(button)
            layout.addLayout(row)
        self.viewLayout.addLayout(layout)
        self.widget.setMinimumWidth(400)

    def _choose(self, action):
        self.clicked_button = action
        self.accept()


class StartupDialogManager(QObject):
    """Create a temporary parent while the main window does not exist yet."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__()
        self._parent = parent

    @contextmanager
    def _dialog(self, *args):
        app = QApplication.instance() or QApplication([sys.argv[0]])
        if not isinstance(app, QApplication):
            raise TypeError("Startup dialogs require a GUI application")
        parent = self._parent
        previous = app.quitOnLastWindowClosed()
        app.setQuitOnLastWindowClosed(False)
        dialog = None
        try:
            if parent is None:
                parent = QWidget()
                parent.setWindowFlags(
                    Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                )
                parent.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
                if screen := app.primaryScreen():
                    parent.setGeometry(screen.availableGeometry())
                parent.show()
            dialog = StartupDialog(parent, *args)
            yield dialog
        finally:
            if dialog is not None:
                dialog.close()
                dialog.deleteLater()
            if self._parent is None and parent is not None:
                parent.close()
                parent.deleteLater()
            app.setQuitOnLastWindowClosed(previous)

    def show_custom(
        self, title, content, *, detail="", buttons=None
    ) -> DialogButton | None:
        if buttons is None:
            buttons = [DialogButton(self.tr("OK"), is_primary=True)]
        with self._dialog(title, content, buttons, detail) as dialog:
            dialog.exec()
            return dialog.clicked_button

    @contextmanager
    def closing(self):
        with self._dialog(
            self.tr("Closing"),
            self.tr("Waiting for the running instance to stop its tasks..."),
            [],
        ) as dialog:
            dialog.show()
            yield

    def show_vcredist_missing(self) -> bool:
        download = DialogButton(self.tr("Open Download Page"), is_primary=True)
        return (
            self.show_custom(
                title=self.tr("Missing Runtime Library"),
                content=self.tr(
                    "Failed to load MAA framework library.\n\n"
                    "Microsoft Visual C++ Redistributable runtime library is missing.\n\n"
                    "Current system: {platform}\n\n"
                    "Please download and install Visual C++ Redistributable, then restart the program."
                ).format(platform="Windows"),
                buttons=[download, DialogButton(self.tr("Exit"))],
            )
            is download
        )

    def show_stale_instance_recovery_failed(self, *, is_admin: bool) -> bool:
        elevate = DialogButton(self.tr("Run as administrator"), is_primary=True)
        if is_admin:
            content = self.tr(
                "The existing instance did not respond and could not be closed automatically.\n\n"
                "Please end the process in Task Manager, then start the program again."
            )
        else:
            content = self.tr(
                "The existing instance did not respond and could not be closed automatically.\n\n"
                "Please try one of the following:\n"
                "• End the process in Task Manager\n"
                '• Right-click the program and choose "Run as administrator"\n\n'
                "If the existing instance was started with administrator privileges, "
                "you must also run as administrator to replace it."
            )
        offer_elevation = not is_admin and sys.platform == "win32"
        buttons = [DialogButton(self.tr("OK"), is_primary=not offer_elevation)]
        if offer_elevation:
            buttons.append(elevate)
        return (
            self.show_custom(
                self.tr("Unable to Start Program"),
                content,
                buttons=buttons,
            )
            is elevate
        )

    def show_exception(
        self, exc_type, exc_value, exc_traceback, *, fatal=False
    ) -> None:
        detail = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
        if fatal:
            title = self.tr("Program Failed to Start")
            content = self.tr(
                "The program failed during startup and could not continue.\n\n"
                "Error type: {exc_type}\n"
                "Error message: {exc_value}\n\n"
                "You can copy the detailed stack trace below and report it to the developer."
            ).format(exc_type=exc_type.__name__, exc_value=str(exc_value))
        else:
            title = self.tr("Program Error")
            content = self.tr(
                "The program encountered an unhandled exception.\n\n"
                "Error type: {exc_type}\n"
                "Error message: {exc_value}\n\n"
                "Below is the detailed stack trace. You can copy it and report to the developer:"
            ).format(exc_type=exc_type.__name__, exc_value=str(exc_value))
        copy = DialogButton(self.tr("Copy Error Info"))
        dismiss = DialogButton(
            self.tr("Exit") if fatal else self.tr("Continue"), is_primary=True
        )
        if (
            self.show_custom(title, content, detail=detail, buttons=[copy, dismiss])
            is copy
        ):
            QApplication.clipboard().setText(detail)

    def show_deprecated_cli(self, deprecated: list[str]) -> None:
        lines = [f"  · {item}" for item in deprecated]
        lines.extend(
            (
                "",
                self.tr("Run python main.py --help or MFW.exe --help for details."),
                self.tr("In packaged builds, use --config-id instead of -c."),
            )
        )
        self.show_custom(
            title=self.tr("Deprecated startup arguments"),
            content=self.tr(
                "MFW will continue starting. Use the following arguments next time."
            ),
            detail="\n".join(lines),
        )
