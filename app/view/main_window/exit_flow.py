"""Non-blocking user confirmation, exit overlay and final Qt close."""

import asyncio

from PySide6.QtCore import QObject, Qt, QTimer, Slot
from PySide6.QtWidgets import QApplication, QDialog, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, FluentIcon, PushButton

from app.desktop.lifetime import DesktopShutdown
from app.utils.logger import logger
from app.widget.activity_ring import ActivityRing
from app.widget.dialogs import MessageBox


class ShutdownOverlay(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.hide()
        self.setStyleSheet("background-color: rgba(0, 0, 0, 110);")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 32, 32, 32)
        layout.setSpacing(12)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.indicator = ActivityRing(self, fallback=FluentIcon.HISTORY)
        self.indicator.setFixedSize(56, 56)
        layout.addWidget(self.indicator, 0, Qt.AlignmentFlag.AlignHCenter)
        label = BodyLabel(self.tr("Stopping task..."), self)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet(
            "color: white; font-size: 18px; font-weight: 600; background: transparent;"
        )
        layout.addWidget(label)
        self.detail = BodyLabel(self.tr("Please wait..."), self)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail.setStyleSheet(
            "color: rgba(255, 255, 255, 0.88); font-size: 13px; background: transparent;"
        )
        layout.addWidget(self.detail)
        self.retry = PushButton(self.tr("Retry"), self)
        self.retry.hide()
        layout.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignHCenter)
        self._cursor = False

    def begin(self):
        parent = self.parentWidget()
        if parent is None:
            return
        self.setGeometry(parent.rect())
        self.retry.hide()
        self.detail.setText(self.tr("Please wait..."))
        self.raise_()
        self.show()
        self.indicator.start()
        if not self._cursor:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            self._cursor = True

    def waiting(self):
        self.detail.setText(
            self.tr("Waiting for tasks and file operations to finish safely...")
        )

    def failed(self):
        self.end()
        self.detail.setText(self.tr("Cleanup failed. Check the logs and try again."))
        self.retry.show()
        self.show()

    def end(self):
        self.indicator.stop()
        self.hide()
        if self._cursor:
            QApplication.restoreOverrideCursor()
            self._cursor = False


class WindowExit(QObject):
    def __init__(self, window, coordinator, preview, archives, updates, cleanup):
        super().__init__(window)
        self.window = window
        self.overlay = ShutdownOverlay(window)
        self.overlay.retry.clicked.connect(self.request)
        self.desktop = DesktopShutdown(
            coordinator, preview, archives, updates, self.overlay.waiting
        )
        self._cleanup = cleanup
        self._watch = None
        self._prompt = None
        self._finalizing = False

    @property
    def started(self):
        return self.desktop.started

    @property
    def completed(self):
        return self.desktop.completed

    def user_close(self):
        if self.started:
            self.request()
            return
        if self._prompt:
            self._prompt.raise_()
            return
        if not self.desktop.coordinator.options.has_drafts:
            self.request()
            return
        if not self.window.isVisible() or self.window.isMinimized():
            self.window.showNormal()
        self._prompt = dialog = MessageBox(
            self.tr("Unsaved changes"),
            self.tr("Some changes have not been saved. Exit and discard them?"),
            self.window,
        )
        dialog.yesButton.setText(self.tr("Discard and exit"))
        dialog.cancelButton.setText(self.tr("Keep editing"))
        dialog.finished.connect(self._answered)
        dialog.open()

    @Slot(int)
    def _answered(self, code):
        if self._prompt is self.sender():
            self._dismiss()
            if code == QDialog.DialogCode.Accepted:
                self.request()

    def _dismiss(self):
        if self._prompt:
            self._prompt.hide()
            self._prompt.deleteLater()
            self._prompt = None

    def prepare(self):
        if self.started:
            return
        self._dismiss()
        self.desktop.begin()
        self.window.stackedWidget.setEnabled(False)
        self.overlay.begin()
        for action in self._cleanup:
            try:
                action()
            except Exception:  # noqa: BLE001 - attempt all independent UI cleanup
                logger.exception("退出时无法清理 %s", action)

    @Slot()
    def request(self):
        self.prepare()
        if self.completed or self._watch is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # The entry point calls finish() after a direct Qt quit.
            logger.debug("等待主入口收尾")
            return
        if not self.overlay.retry.isHidden():
            self.overlay.begin()
        self._watch = loop.create_task(self._close_window(), name="window-close")

    async def _close_window(self):
        try:
            await self.desktop.wait()
        except Exception:  # noqa: BLE001 - leave the window alive for a retry
            logger.exception("关闭桌面服务失败")
            self.overlay.failed()
        else:
            if not self._finalizing:
                QTimer.singleShot(0, self.window, self.window.close)
        finally:
            self._watch = None

    async def finish(self):
        """Fallback when Qt quit without asking the window to close."""
        self._finalizing = True
        self.prepare()
        try:
            await self.desktop.wait()
        finally:
            self.overlay.end()
