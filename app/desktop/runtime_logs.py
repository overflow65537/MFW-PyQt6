"""A configuration's log history and the images captured at append time."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from io import BytesIO
from time import strftime

from PIL import Image, ImageChops
from PySide6.QtCore import QObject, Signal, Slot

from app.common.config import cfg
from app.desktop.log_archive import LiveImage
from app.utils.logger import logger


@dataclass(frozen=True, slots=True)
class RuntimeLogEntry:
    level: str
    text: str
    timestamp: str
    task_id: str | None = None
    task_name: str | None = None
    image_bytes: bytes | None = field(default=None, repr=False)


def _encode_png(frame: Image.Image) -> bytes:
    short = min(frame.size)
    if short > 720:
        size = tuple(dimension * 720 // short for dimension in frame.size)
        frame = frame.resize(size, Image.Resampling.BILINEAR)
    buffer = BytesIO()
    frame.save(buffer, format="PNG", compress_level=1)
    return buffer.getvalue()


def _similar(sample: Image.Image, previous: Image.Image) -> bool:
    counts = ImageChops.difference(previous, sample).histogram()
    # Similarity = 1 - mean absolute difference / 255. Reuse at 0.99 or above.
    difference = sum(value * count for value, count in enumerate(counts))
    return difference * 100 <= 255 * sample.width * sample.height


class LogImages:
    """Borrow the monitor's own frame. Only sample a frame if a task logs it."""

    def __init__(self, connection: Callable[[], str | None] | None = None):
        self._connection = connection
        self.invalidate()

    def invalidate(self):
        self._frame = None
        self._connection_id = None
        self.clear_cache()

    def clear_cache(self):
        self._sample = None
        self._size = None
        self._png = None
        self._pending = self._frame is not None

    def update(self, frame, connection_id: str | None = None):
        if not isinstance(frame, Image.Image) or min(frame.size) < 1:
            self.invalidate()
            return
        if connection_id is None and self._connection:
            connection_id = self._connection()
        if connection_id != self._connection_id:
            self.clear_cache()
        self._connection_id = connection_id
        self._frame = frame
        self._pending = True

    def capture(self) -> bytes | None:
        if self._connection and self._connection_id != self._connection():
            self.invalidate()
        if not self._pending:
            return self._png
        self._pending = False
        try:
            frame = self._frame
            if frame.mode != "RGB":
                frame = frame.convert("RGB")
            sample = frame.resize((64, 64), Image.Resampling.NEAREST).convert("L")
            if frame.size == self._size and _similar(sample, self._sample):
                return self._png
            self._png = _encode_png(frame)
            self._sample = sample
            self._size = frame.size
            return self._png
        except (OSError, ValueError, RuntimeError, TypeError, MemoryError) as exc:
            logger.warning("Could not encode log image (%s)", type(exc).__name__)
            self.invalidate()
            return None


class RuntimeLogStore(QObject):
    """The task panel and archive share a window over the raw text history."""

    entry_added = Signal(object)
    cleared = Signal()
    resized = Signal()

    def __init__(
        self,
        *,
        max_entries: int | None = None,
        task_id_provider: Callable[[], str | None] | None = None,
        task_name_provider: Callable[[], str | None] | None = None,
        images: LogImages | None = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._task_id = task_id_provider
        self._task_name = task_name_provider
        self._images = images
        self._entries: list[RuntimeLogEntry] = []
        self._max_entries = None if max_entries is None else max(1, int(max_entries))
        self._capacity = self.visible_limit = 0
        self._window_changed = cfg.log_max_images.valueChanged.connect(self._resize)
        self._resize()

    @property
    def entries(self) -> tuple[RuntimeLogEntry, ...]:
        return tuple(self._entries)

    def snapshot_images(self) -> tuple[LiveImage, ...]:
        return tuple(
            LiveImage(index, entry.timestamp, entry.task_name, entry.image_bytes)
            for index, entry in enumerate(self._entries[-self.visible_limit :])
            if entry.image_bytes
        )

    def set_max_entries(self, value: int):
        self._max_entries = max(1, int(value))
        self._resize()

    @Slot()
    def _resize(self):
        if self._window_changed is None:
            return
        window = max(1, int(cfg.get(cfg.log_max_images)))
        # An explicit limit is authoritative. A larger user-configured window
        # otherwise needs enough history to survive a rebind.
        capacity = max(500, window) if self._max_entries is None else self._max_entries
        if self.visible_limit == min(capacity, window) and capacity == self._capacity:
            return
        self.visible_limit = min(capacity, window)
        self._capacity = capacity
        del self._entries[:-capacity]
        for i in range(len(self._entries) - self.visible_limit):
            self._release_image(i)
        self.resized.emit()

    def _release_image(self, index: int):
        entry = self._entries[index]
        if entry.image_bytes:
            # Entries already handed to a consumer must stay unchanged.
            self._entries[index] = replace(entry, image_bytes=None)

    @Slot(str, str)
    def append(self, level: str, text: str):
        if self._window_changed is None:
            return
        if not self._entries:
            self._resize()
        task_id = self._task_id() if self._task_id else None
        name = self._task_name() if task_id and self._task_name else None
        entry = RuntimeLogEntry(
            level=str(level or "INFO").upper(),
            text=str(text or ""),
            timestamp=strftime("%H:%M:%S"),
            task_id=task_id,
            task_name=name or task_id,
            image_bytes=self._images.capture() if task_id and self._images else None,
        )
        self._entries.append(entry)
        if len(self._entries) > self._capacity:
            self._entries.pop(0)
        if len(self._entries) > self.visible_limit:
            self._release_image(-self.visible_limit - 1)
        logger.info("[%s] %s", entry.level, entry.text)
        self.entry_added.emit(entry)

    @Slot()
    def clear(self):
        self._entries.clear()
        if self._images:
            self._images.clear_cache()
        self.cleared.emit()

    def close(self):
        if self._window_changed is not None:
            QObject.disconnect(self._window_changed)
            self._window_changed = None
            self._task_id = self._task_name = self._images = None
            self.clear()
