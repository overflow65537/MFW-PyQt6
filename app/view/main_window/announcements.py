"""Show a single announcement without nesting the qasync event loop."""

from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.desktop.announcements import read_announcement
from app.utils.version_policy import is_welcome_announcement_auto_show_permitted
from app.widget.notice_message import DelayedCloseNoticeMessageBox, NoticeMessageBox


class Announcements(QObject):
    ready = Signal()

    def __init__(self, window, interface):
        super().__init__(window)
        self.window = window
        self.interface = interface
        self.dialog = None
        self._record = None
        self._closed = False
        self.enabled = not cfg.get(cfg.multi_resource_adaptation)

    def schedule(self):
        QTimer.singleShot(0, self, self.initial)

    def initial(self):
        if self._closed:
            return
        if self.dialog:
            return
        if self.enabled and is_welcome_announcement_auto_show_permitted(
            interface=self.interface.data
        ):
            self._present(auto=True)
        else:
            self.ready.emit()

    @Slot()
    def show(self):
        if self.enabled and not self._closed:
            self._present(auto=False)

    def _present(self, *, auto):
        if self.dialog:
            self.dialog.raise_()
            return
        bulletin = read_announcement(
            Path.cwd(),
            self.tr("Welcome"),
            str(self.interface.data.get("welcome") or ""),
        )
        changed = bulletin.changed(cfg.get(cfg.announcement))
        if auto and not changed:
            self.ready.emit()
            return
        if not bulletin.sections:
            signalBus.info_bar_requested.emit(
                "info", self.tr("There is no announcement at the moment.")
            )
            return
        box = DelayedCloseNoticeMessageBox if changed else NoticeMessageBox
        self.dialog = dialog = box(
            parent=self.window,
            title=self.tr("Announcement"),
            content=bulletin.sections,
            base_path=Path.cwd() / "resource" / "announcement",
        )
        self._record = bulletin.record() if changed else None
        dialog.button_yes.hide()
        dialog.button_cancel.setText(self.tr("Close"))
        dialog.finished.connect(self._finished)
        dialog.setModal(True)
        dialog.show()

    def _finished(self):
        self._dismiss()
        if self._closed:
            return
        if self._record and self.enabled:
            cfg.set(cfg.announcement, self._record)
        self._record = None
        self.ready.emit()

    def _dismiss(self):
        if self.dialog:
            dialog, self.dialog = self.dialog, None
            dialog.hide()
            dialog.deleteLater()

    def disable(self):
        self.enabled = False
        self._record = None
        if self.dialog:
            self._dismiss()
            if not self._closed:
                self.ready.emit()

    def shutdown(self):
        self._closed = True
        self.disable()
