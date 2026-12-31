"""Validate staged archives before an update can touch an installation directory."""

import gzip
import json
import tarfile
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from app.utils.archive_seven import import_py7zr


@dataclass(frozen=True, slots=True)
class VerifiedArchive:
    path: Path
    extension: str


def relative_name(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if (
        not path.parts
        or path.is_absolute()
        or ".." in path.parts
        or "\\" in name
        or ":" in name
        or "\x00" in name
        or any(
            part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved()
            for part in path.parts
        )
    ):
        raise ValueError("Invalid archive member")
    return path


def _manifest(
    files: set[PurePosixPath], incremental: bool | None
) -> PurePosixPath | None:
    if not files:
        raise ValueError("Empty archive")
    if incremental is None:
        return None
    # MFW-Updater unwraps single-directory packages before locating the manifest.
    root = PurePosixPath()
    while True:
        children = {path.parts[len(root.parts)] for path in files}
        if len(children) != 1:
            break
        child = root / next(iter(children))
        if child in files or child.suffix.lower() == ".app":
            break
        root = child
    markers = {root / "changes.json", root / "change.json"} & files
    if len(markers) != int(incremental):
        raise ValueError("Package type does not match its manifest")
    return next(iter(markers), None)


def _check_manifest(
    raw: bytes, marker: PurePosixPath, files: set[PurePosixPath]
) -> None:
    data = json.loads(raw.decode("utf-8-sig"))
    fields = ("added", "modified", "deleted")
    if not isinstance(data, dict) or not any(field in data for field in fields):
        raise ValueError("Invalid incremental manifest")
    for field in fields:
        items = data.get(field, [])
        if not isinstance(items, list):
            raise TypeError("Invalid incremental file list")
        for item in items:
            if not isinstance(item, str):
                raise TypeError("Invalid incremental entry")
            path = marker.parent / relative_name(item)
            if path == marker or (path in files) == (field == "deleted"):
                raise ValueError("Incremental manifest does not match payload")


def _check_zip(path: Path, incremental: bool | None, checkpoint: Callable) -> None:
    with zipfile.ZipFile(path) as archive:
        entries = {}
        for info in archive.infolist():
            if info.is_dir():
                continue
            name = relative_name(info.filename)
            if name in entries:
                raise ValueError("Duplicate file")
            entries[name] = info
        files = set(entries)
        marker = _manifest(files, incremental)
        for name, info in entries.items():
            checkpoint()
            with archive.open(info) as stream:
                if name == marker:
                    _check_manifest(stream.read(), name, files)
                else:
                    # Reading every member to EOF verifies its ZIP CRC.
                    while stream.read(1024 * 1024):
                        checkpoint()


def _check_tar(path: Path, incremental: bool | None, checkpoint: Callable) -> None:
    files = set()
    manifests = {}
    with gzip.open(path, "rb") as stream:
        with tarfile.open(fileobj=stream, mode="r|") as archive:
            for info in archive:
                checkpoint()
                if info.isdir():
                    continue
                name = relative_name(info.name)
                if name in files:
                    raise ValueError("Duplicate file")
                files.add(name)
                if incremental and name.name in ("change.json", "changes.json"):
                    if not info.isfile():
                        raise ValueError("Invalid manifest")
                    with archive.extractfile(info) as entry:
                        manifests[name] = entry.read()
        # tarfile stops at the tar end blocks. Read the gzip trailer as well.
        while stream.read(1024 * 1024):
            checkpoint()
    marker = _manifest(files, incremental)
    if marker:
        _check_manifest(manifests[marker], marker, files)


def _check_seven(path: Path, incremental: bool | None) -> None:
    py7zr = import_py7zr()
    if not py7zr:
        raise ValueError("7-Zip not available")
    try:
        with py7zr.SevenZipFile(path, mode="r") as archive:
            files = {
                relative_name(item.filename)
                for item in archive.list()
                if not item.is_directory
            }
            marker = _manifest(files, incremental)
            if archive.testzip() is not None:
                raise ValueError("Invalid 7-Zip contents")
            if marker:
                from py7zr.io import BytesIOFactory

                archive.reset()
                factory = BytesIOFactory(limit=16 * 1024 * 1024)
                archive.extract(targets=[str(marker)], factory=factory)
                manifest = factory.get(str(marker))
                manifest.seek(0)
                _check_manifest(manifest.read(), marker, files)
    except (py7zr.exceptions.ArchiveError, KeyError, IndexError) as exc:
        raise ValueError("Invalid 7-Zip contents") from exc


def validate_archive(
    path: Path,
    *,
    incremental: bool | None = None,
    checkpoint: Callable[[], None] = lambda: None,
) -> VerifiedArchive:
    """Detect actual format, including ZIP/7z SFX. Propagate local I/O errors."""
    checkpoint()
    try:
        with path.open("rb") as handle:
            magic = handle.read(2)
        if zipfile.is_zipfile(path):
            _check_zip(path, incremental, checkpoint)
            extension = ".zip"
        elif magic == b"\x1f\x8b":
            _check_tar(path, incremental, checkpoint)
            extension = ".tar.gz"
        else:
            _check_seven(path, incremental)
            extension = ".7z"
    except (
        TypeError,
        tarfile.TarError,
        zipfile.BadZipFile,
        gzip.BadGzipFile,
        zlib.error,
        EOFError,
        RuntimeError,
    ) as exc:
        raise ValueError("Invalid archive") from exc
    checkpoint()
    return VerifiedArchive(path, extension)
