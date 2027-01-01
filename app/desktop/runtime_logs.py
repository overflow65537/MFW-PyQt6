"""A configuration's log history and the images captured at append time."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from io import BytesIO
from time import strftime

from PIL import Image, ImageChops
from PySide6.QtCore import QMetaMethod, QObject, Signal, Slot

from app.common.config import cfg
from app.desktop.log_archive import LiveImage
from app.utils.logger import logger

MAX_LOG_IMAGE_BYTES = 64 * 1024 * 1024
MAX_FRAME_PIXELS = 4096 * 2160
MAX_FRAME_EDGE = 8192


@dataclass(frozen=True, slots=True)
class RuntimeLogEntry:
    level: str
    text: str
    timestamp: str
    task_id: str | None = None
    task_name: str | None = None
    image_bytes: bytes | None = field(default=None, repr=False)
    pending_image: Future[bytes | None] | None = field(default=None, repr=False)


def _encode_png(frame: Image.Image) -> bytes:
    short = min(frame.size)
    if short > 720:
        size = (frame.width * 720 // short, frame.height * 720 // short)
        frame = frame.resize(size, Image.Resampling.BILINEAR)
    buffer = BytesIO()
    frame.save(buffer, format="PNG", compress_level=1)
    return buffer.getvalue()


def _similar(sample: Image.Image, previous: Image.Image) -> bool:
    counts = ImageChops.difference(previous, sample).histogram()
    # Similarity = 1 - mean absolute difference / 255. Reuse at 0.99 or above.
    difference = sum(value * count for value, count in enumerate(counts))
    return difference * 100 <= 255 * sample.width * sample.height


class _ImageCache:
    """Used sequentially on the encoder thread. A reset starts a fresh cache."""

    def __init__(self):
        self.size = self.sample = self.png = None

    def encode(self, frame: Image.Image) -> bytes | None:
        try:
            sample = frame.resize((64, 64), Image.Resampling.NEAREST).convert("L")
            if (
                self.sample is not None
                and frame.size == self.size
                and _similar(sample, self.sample)
            ):
                return self.png
            png = _encode_png(frame if frame.mode == "RGB" else frame.convert("RGB"))
            if len(png) <= MAX_LOG_IMAGE_BYTES:
                self.size, self.sample, self.png = frame.size, sample, png
                return png
        except (OSError, ValueError, RuntimeError, TypeError, MemoryError) as exc:
            logger.warning("Could not encode log image (%s)", type(exc).__name__)
        self.size = self.sample = self.png = None
        return None


class LogImageEncoder:
    """One worker per desktop, with room for one running and one waiting frame."""

    def __init__(self):
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="log-image")
        self._pending = set()

    @property
    def full(self):
        return len(self._pending) >= 2

    def submit(self, cache, frame, ready):
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # Standalone callers with no event loop cannot receive completions.
            return cache.encode(frame)
        try:
            job = self._pool.submit(cache.encode, frame)
        except RuntimeError:
            return None
        self._pending.add(job)

        def finished(result):
            self._pending.discard(job)
            if result.cancelled():
                ready(job, None)
            elif error := result.exception():
                logger.warning("Log image worker failed (%s)", type(error).__name__)
                ready(job, None)
            else:
                ready(job, result.result())

        # The archive holds the original concurrent future and can resolve it
        # independently, even if the view or the log store has since gone away.
        asyncio.wrap_future(job, loop=loop).add_done_callback(finished)
        return job

    async def close(self):
        await asyncio.to_thread(self._pool.shutdown)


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
        self._cache = _ImageCache()
        self._image = None
        self._pending = self._frame is not None

    def update(self, frame, connection_id: str | None = None):
        if (
            not isinstance(frame, Image.Image)
            or min(frame.size) < 1
            or max(frame.size) > MAX_FRAME_EDGE
            or frame.width * frame.height > MAX_FRAME_PIXELS
        ):
            self.invalidate()
            return
        if connection_id is None and self._connection:
            connection_id = self._connection()
        if connection_id != self._connection_id:
            self.clear_cache()
        self._connection_id = connection_id
        self._frame = frame
        self._pending = True

    def capture(self, encoder=None, ready=None) -> bytes | Future[bytes | None] | None:
        if self._connection and self._connection_id != self._connection():
            self.invalidate()
        if self._pending and self._frame is not None:
            if encoder and encoder.full:
                # This row has no image. A later log can still try the same frame.
                return None
            self._pending = False
            self._image = (
                encoder.submit(self._cache, self._frame, ready)
                if encoder
                else self._cache.encode(self._frame)
            )
        return self._image

    def resolve(self, job, png):
        if self._image is job:
            self._image = png


class RuntimeLogStore(QObject):
    """The task panel and archive share a window over the raw text history."""

    entry_added = Signal(object)
    task_entry_added = Signal(object)
    image_changed = Signal(object, object)
    cleared = Signal()
    resized = Signal()

    def __init__(
        self,
        *,
        max_entries: int | None = None,
        task_id_provider: Callable[[], str | None] | None = None,
        task_name_provider: Callable[[], str | None] | None = None,
        images: LogImages | None = None,
        encoder: LogImageEncoder | None = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._task_id = task_id_provider
        self._task_name = task_name_provider
        self._images = images
        self._encoder = encoder
        self._entries: list[RuntimeLogEntry] = []
        self._max_entries = None if max_entries is None else max(1, int(max_entries))
        self._capacity = self.visible_limit = 0
        self._task_signal = QMetaMethod.fromSignal(self.task_entry_added)
        self._window_changed = cfg.log_max_images.valueChanged.connect(self._resize)
        self._resize()

    @property
    def entries(self) -> tuple[RuntimeLogEntry, ...]:
        return tuple(self._entries)

    def snapshot_images(self) -> tuple[LiveImage, ...]:
        return tuple(
            LiveImage(
                index,
                entry.timestamp,
                entry.task_name or entry.task_id or "",
                image,
                task_id=entry.task_id,
            )
            for index, entry in enumerate(self._entries[-self.visible_limit :])
            if (image := entry.image_bytes or entry.pending_image) is not None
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
        self._drop_unused_cache()
        self.resized.emit()

    def _drop_unused_cache(self):
        if self._images and not any(
            self._entries[i].image_bytes or self._entries[i].pending_image
            for i in self._visible_indices()
        ):
            self._images.clear_cache()

    def _release_image(self, index: int):
        entry = self._entries[index]
        if entry.image_bytes or entry.pending_image:
            # Entries already handed to a consumer must stay unchanged.
            self._entries[index] = replace(entry, image_bytes=None, pending_image=None)

    def _visible_indices(self):
        end = len(self._entries)
        return range(max(0, end - self.visible_limit), end)

    def _trim_images(self):
        # Count shared PNGs once without hashing the bytes on the UI thread.
        remaining = MAX_LOG_IMAGE_BYTES
        seen = set()
        evicted = {}
        for index in reversed(self._visible_indices()):
            png = self._entries[index].image_bytes
            if png is None:
                continue
            key = id(png)
            if key not in seen:
                seen.add(key)
                remaining -= len(png)
                if remaining < 0:
                    evicted[key] = png
            if key in evicted:
                self._release_image(index)
        for png in evicted.values():
            self.image_changed.emit(png, None)

    def _image_ready(self, job, png):
        if self._images is None:
            return
        self._images.resolve(job, png)
        changed = False
        for index in self._visible_indices():
            entry = self._entries[index]
            if entry.pending_image is job:
                self._entries[index] = replace(
                    entry, pending_image=None, image_bytes=png
                )
                changed = True
        if changed:
            self.image_changed.emit(job, png)
            if png:
                self._trim_images()

    @Slot(str, str)
    def append(self, level: str, text: str):
        if self._window_changed is None:
            return
        if not self._entries:
            self._resize()
        task_id = self._task_id() if self._task_id else None
        name = self._task_name() if task_id and self._task_name else None
        image = (
            self._images.capture(self._encoder, self._image_ready)
            if task_id and self._images
            else None
        )
        entry = RuntimeLogEntry(
            level=str(level or "INFO").upper(),
            text=str(text or ""),
            timestamp=strftime("%H:%M:%S"),
            task_id=task_id,
            task_name=name or task_id,
            image_bytes=image if isinstance(image, bytes) else None,
            pending_image=image if isinstance(image, Future) else None,
        )
        self._entries.append(entry)
        if len(self._entries) > self.visible_limit:
            index = -self.visible_limit - 1
            expired = self._entries[index]
            self._release_image(index)
            if image is None and (expired.image_bytes or expired.pending_image):
                self._drop_unused_cache()
        if len(self._entries) > self._capacity:
            self._entries.pop(0)
        if entry.image_bytes and (
            len(self._entries) == 1 or self._entries[-2].image_bytes is not image
        ):
            self._trim_images()
        # Only a live task panel opts into gui.log. Debug-only subscribers and
        # replays must never broaden the set of persisted messages.
        if self.isSignalConnected(self._task_signal):
            logger.info("[%s] %s", entry.level, entry.text)
            self.task_entry_added.emit(entry)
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
            if self._images:
                self._images.invalidate()
            self._task_id = self._task_name = self._images = None
            self.clear()
