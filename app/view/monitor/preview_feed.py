"""Last rendered image shared with the task page. No device or page references."""

from time import monotonic

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QPixmap


class PreviewFeed(QObject):
    preview_pixmap_changed = Signal(QPixmap)
    preview_cleared = Signal()
    loading_changed = Signal(bool)
    open_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pixmap = None
        self.loading_since = None

    @property
    def loading(self):
        return self.loading_since is not None

    def publish(self, pixmap):
        if pixmap.isNull():
            return
        self.pixmap = pixmap
        if self.loading:
            self.set_loading(False)
        self.preview_pixmap_changed.emit(pixmap)

    def clear(self):
        self.pixmap = None
        self.set_loading(False)
        self.preview_cleared.emit()

    def set_loading(self, value):
        value = value and self.pixmap is None
        if self.loading != value:
            self.loading_since = monotonic() if value else None
            self.loading_changed.emit(value)
