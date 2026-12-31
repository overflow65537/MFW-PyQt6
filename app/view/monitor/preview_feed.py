"""Last rendered image shared with the task page. No device or page references."""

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
        self.loading = False

    def publish(self, pixmap):
        self.pixmap = pixmap
        self.preview_pixmap_changed.emit(pixmap)

    def clear(self):
        self.pixmap = None
        self.preview_cleared.emit()

    def set_loading(self, value):
        if self.loading != value:
            self.loading = value
            self.loading_changed.emit(value)
