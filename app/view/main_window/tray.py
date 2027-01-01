"""System tray ownership and delayed minimization on Windows."""

import sys

from PySide6.QtCore import QObject, QTimer, Slot
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from app.common.config import cfg
from app.utils.asset_paths import app_logo_icon


class WindowTray(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.icon = None
        self._menu = None
        self._closed = False
        cfg.minimize_to_tray_on_minimize_windows.valueChanged.connect(
            self._setting_changed
        )

    @Slot(bool)
    def _setting_changed(self, enabled):
        if not enabled and self.icon:
            if not self._closed and not self.window.isVisible():
                self.restore()
            self._dispose()

    def _ensure(self):
        if (
            self._closed
            or sys.platform != "win32"
            or not QSystemTrayIcon.isSystemTrayAvailable()
        ):
            return False
        if self.icon is not None:
            return True
        icon = self.window.windowIcon()
        self.icon = QSystemTrayIcon(
            icon if not icon.isNull() else app_logo_icon(), self
        )
        self.icon.setToolTip(self.window.windowTitle() or "MFW")
        self._menu = menu = QMenu(self.window)
        menu.addAction(self.tr("Show"), self.restore)
        menu.addAction(self.tr("Hide"), self.hide)
        menu.addSeparator()
        menu.addAction(self.tr("Quit"), self.window.close)
        self.icon.setContextMenu(menu)
        self.icon.activated.connect(self._activate)
        self.icon.show()
        return True

    def _activate(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.restore()

    def on_window_state_change(self):
        if self.window.isMinimized():
            QTimer.singleShot(0, self, self._hide_if_minimized)

    def _hide_if_minimized(self):
        if self.window.isMinimized() and cfg.get(
            cfg.minimize_to_tray_on_minimize_windows
        ):
            self.hide()

    def hide(self):
        if self._ensure():
            self.window.hide()

    def restore(self):
        if not self._closed:
            self.window.showNormal()
            self.window.raise_()
            self.window.activateWindow()

    def notify(self, message):
        if not self._ensure() or self.icon is None:
            return False
        self.icon.showMessage(
            self.window.windowTitle() or "MFW",
            message,
            QSystemTrayIcon.MessageIcon.Information,
            5000,
        )
        return True

    def _dispose(self):
        if self.icon is not None:
            self.icon.hide()
            self.icon.deleteLater()
            self.icon = None
        if self._menu is not None:
            self._menu.deleteLater()
            self._menu = None

    def close(self):
        self._closed = True
        self._dispose()
