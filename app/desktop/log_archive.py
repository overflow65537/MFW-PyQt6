"""Data-only inputs for log preview and packaging. No live configuration or widgets."""

from __future__ import annotations

import logging
from collections import Counter
from concurrent.futures import Future, wait
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event
from time import monotonic, time
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from app.core.utils.debug_cleanup import build_debug_retention, cleanup_old_debug_files
from app.core.utils.maafw_log_files import (
    is_maafw_log_name,
    read_log_tail,
    should_tail_trim,
)
from app.utils.release_notes import _safe_path_segment, _safe_version_file_stem

logger = logging.getLogger(__name__)

TimeRangeValue = timedelta | None


@dataclass(frozen=True, slots=True)
class LogZipOptions:
    include_maafw_logs: bool = True
    include_gui_logs: bool = True
    include_other_text_logs: bool = True
    include_other_files: bool = True
    include_on_error_images: bool = True
    include_vision_images: bool = True
    include_screenshot_images: bool = True
    include_other_images: bool = True
    include_live_images: bool = True
    maafw_logs_time_range: TimeRangeValue = None
    gui_logs_time_range: TimeRangeValue = None
    other_text_logs_time_range: TimeRangeValue = None
    on_error_time_range: TimeRangeValue = None
    vision_time_range: TimeRangeValue = None
    screenshot_time_range: TimeRangeValue = None
    other_images_time_range: TimeRangeValue = None

    def has_any_selection(self) -> bool:
        return any(
            getattr(self, field.name)
            for field in fields(self)
            if field.name.startswith("include_")
        )


@dataclass(frozen=True, slots=True)
class LogZipPreview:
    maafw_logs_size: int = 0
    gui_logs_size: int = 0
    other_text_logs_size: int = 0
    other_files_size: int = 0
    on_error_images_size: int = 0
    vision_images_size: int = 0
    screenshot_images_size: int = 0
    other_images_size: int = 0
    live_images_size: int = 0
    total_size: int = 0


@dataclass(frozen=True, slots=True)
class LiveImage:
    index: int
    timestamp: str
    task_name: str
    pixels: bytes | Future[bytes | None]
    task_id: str | None = None

    def resolve(self, cancel: Event) -> bytes | None:
        """Only the archive worker waits. Cancelling a preview never cancels a capture."""
        pixels = self.pixels
        if isinstance(pixels, bytes):
            return pixels
        while not pixels.done():
            _check(cancel)
            wait((pixels,), timeout=0.05)
        _check(cancel)
        if pixels.cancelled() or pixels.exception() is not None:
            return None
        return pixels.result()


@dataclass(frozen=True, slots=True)
class ArchiveRequest:
    options: LogZipOptions
    resource: str
    version: str
    images: tuple[LiveImage, ...] = ()


@dataclass(frozen=True, slots=True)
class ArchiveResult:
    path: Path | None = None
    skipped: tuple[str, ...] = ()
    reason: str = ""
    detail: str = ""


@dataclass(frozen=True, slots=True)
class _Entry:
    category: str
    name: str
    size: int
    path: Path | None = None
    data: bytes = b""


class ArchiveCancelled(Exception):
    pass


_IMAGES = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"}
_IMAGE_DIRS = {"on_error", "vision", "screenshot"}
_TAIL_BYTES = 100 * 1024 * 1024
_ARCHIVE_MARK = b"MFW-ChainFlow log archive"


def clean_debug_files(root: Path, framework_managed: bool):
    debug = root / "debug"
    for path in cleanup_old_debug_files(
        debug, build_debug_retention(framework_managed)
    ):
        logger.info("删除过期文件 %s", path)


def _category(relative):
    """Classify first, so unchecking a category cannot re-add it via Other."""
    suffix = relative.suffix.lower()
    if suffix in _IMAGES:
        if relative.parts[0] in _IMAGE_DIRS:
            return relative.parts[0] + "_images"
        return "other_images" if suffix in {".png", ".jpg", ".jpeg"} else None
    if len(relative.parts) == 1:
        if is_maafw_log_name(relative.name):
            return "maafw_logs"
        if relative.name.lower().startswith("gui.log"):
            return "gui_logs"
        if suffix == ".zip":
            return None
    if suffix in {".log", ".txt"}:
        return "other_text_logs"
    return "other_files"


def _live_entry(first: LiveImage, last: int, pixels: bytes):
    indices = f"{first.index:04d}"
    if first.index != last:
        indices += f"_[{first.index:04d}-{last:04d}]"
    task = _safe_path_segment(first.task_name, "Unknown").replace(" ", "_")
    stamp = _safe_path_segment(first.timestamp, "unknown")
    return _Entry(
        "live_images", f"live/{indices}_{task}_{stamp}.png", len(pixels), data=pixels
    )


def _live_entries(images: tuple[LiveImage, ...], cancel: Event):
    # A filename can represent one consecutive run of the same task and timestamp.
    first, last, previous = None, -1, b""
    for image in images:
        _check(cancel)
        pixels = image.resolve(cancel)
        if not pixels:
            continue
        if first is not None:
            if (
                image.index == last + 1
                and image.task_id == first.task_id
                and image.task_name == first.task_name
                and image.timestamp == first.timestamp
                and pixels == previous
            ):
                last = image.index
                continue
            yield _live_entry(first, last, previous)
        first, last, previous = image, image.index, pixels
    if first is not None:
        yield _live_entry(first, last, previous)


def _check(cancel: Event):
    if cancel.is_set():
        raise ArchiveCancelled


def _collect(root: Path, request: ArchiveRequest, cancel: Event):
    reference = time()
    debug = (root / "debug").resolve()
    options = request.options
    for path in debug.rglob("*"):
        _check(cancel)
        relative = path.relative_to(debug)
        category = _category(relative)
        if not category or not getattr(options, f"include_{category}"):
            continue
        try:
            if not path.is_file() or not path.resolve().is_relative_to(debug):
                continue
            stat = path.stat()
        except OSError:
            continue
        key = (
            category.removesuffix("_images") if category != "other_images" else category
        )
        period = getattr(options, f"{key}_time_range", None)
        if period is not None and stat.st_mtime < reference - period.total_seconds():
            continue
        yield _Entry(category, relative.as_posix(), stat.st_size, path=path)
    if options.include_live_images:
        yield from _live_entries(request.images, cancel)


def preview(root: Path, request: ArchiveRequest, cancel: Event):
    sizes = Counter()
    for entry in _collect(root, request, cancel):
        sizes[f"{entry.category}_size"] += entry.size
    return LogZipPreview(**sizes, total_size=sum(sizes.values()))


def _write_entry(target, entry, cancel, skipped):
    if entry.path is None:
        target.writestr(entry.name, entry.data)
        return
    path = entry.path
    try:
        if should_tail_trim(path.name) and entry.size > _TAIL_BYTES:
            # Only trim uncompressed active/legacy logs. Gzip backups are binary.
            from io import BytesIO

            stream = BytesIO(read_log_tail(path, _TAIL_BYTES))
            _check(cancel)
        else:
            stream = path.open("rb")
    except OSError as exc:
        skipped.append(f"{entry.name} ({exc})")
        return
    with stream, target.open(entry.name, "w") as dest:
        while True:
            _check(cancel)
            try:
                chunk = stream.read(512 * 1024)
            except OSError as exc:
                skipped.append(f"{entry.name} ({exc})")
                return
            if not chunk:
                return
            dest.write(chunk)


def _clean_previous(current):
    # Only retire our own reports, after the replacement is complete.
    for old in current.parent.glob("*.zip"):
        if old == current or old.is_symlink():
            continue
        try:
            with ZipFile(old) as archive:
                ours = archive.comment == _ARCHIVE_MARK
            if ours:
                old.unlink()
        except (OSError, BadZipFile) as exc:
            logger.debug("保留未识别的压缩包 %s (%s)", old, exc)


def package(root: Path, request: ArchiveRequest, cancel: Event, progress):
    _check(cancel)
    if not (root / "debug").is_dir():
        return ArchiveResult(reason="missing")
    entries = sorted(_collect(root, request, cancel), key=lambda entry: entry.name)
    if not entries:
        return ArchiveResult(reason="empty")
    name = _safe_path_segment(request.resource)
    version = _safe_version_file_stem(request.version, "unknown")
    stamp = datetime.now(UTC).astimezone().strftime("%Y%m%d_%H%M%S")
    directory = root / "report"
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / f"{name}-{version}-{stamp}.zip"
    suffix = 0
    while output.exists():
        suffix += 1
        output = directory / f"{name}-{version}-{stamp}-{suffix}.zip"
    skipped = []
    with NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as temp:
        pending = Path(temp.name)
    try:
        with ZipFile(pending, "w", compression=ZIP_DEFLATED) as target:
            target.comment = _ARCHIVE_MARK
            last = 0.0
            for index, entry in enumerate(entries):
                _check(cancel)
                now = monotonic()
                if not index or now - last > 0.05:
                    progress(index, len(entries), Path(entry.name).name)
                    last = now
                _write_entry(target, entry, cancel, skipped)
        _check(cancel)
        pending.replace(output)
    finally:
        pending.unlink(missing_ok=True)
    progress(len(entries), len(entries), "")
    _clean_previous(output)
    return ArchiveResult(path=output, skipped=tuple(skipped))
