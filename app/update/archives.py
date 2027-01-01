"""Validate staged archives before an update can touch an installation directory."""

import gzip
import json
import lzma
import struct
import tarfile
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from app.utils.archive_seven import seven_payload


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


def _file_name(name: str, directory: bool) -> PurePosixPath | None:
    # A tar created from "." often has an explicit root entry. Other directory
    # names must pass the same checks as the files the installer will extract.
    if directory and name in (".", "./"):
        return None
    path = relative_name(name)
    return None if directory else path


def _manifest(files: set[PurePosixPath], incremental: bool) -> PurePosixPath | None:
    if not files:
        raise ValueError("Empty archive")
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


def _check_zip(path: Path, incremental: bool, checkpoint: Callable) -> None:
    with zipfile.ZipFile(path) as archive:
        entries = {}
        for info in archive.infolist():
            name = _file_name(info.filename, info.is_dir())
            if name is None:
                continue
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


def _check_tar(path: Path, incremental: bool, checkpoint: Callable) -> None:
    files = set()
    manifests = {}
    with gzip.open(path, "rb") as stream:
        with tarfile.open(fileobj=stream, mode="r|") as archive:
            for info in archive:
                checkpoint()
                name = _file_name(info.name, info.isdir())
                if name is None:
                    continue
                if name in files:
                    raise ValueError("Duplicate file")
                files.add(name)
                if incremental and name.name in ("change.json", "changes.json"):
                    if not info.isfile():
                        raise ValueError("Invalid manifest")
                    entry = archive.extractfile(info)
                    if entry is None:
                        raise ValueError("Missing manifest data")
                    with entry:
                        manifests[name] = entry.read()
        # tarfile stops at the tar end blocks. Read the gzip trailer as well.
        while stream.read(1024 * 1024):
            checkpoint()
    marker = _manifest(files, incremental)
    if marker:
        _check_manifest(manifests[marker], marker, files)


def _check_seven(path: Path, incremental: bool, checkpoint: Callable) -> None:
    from py7zr import SevenZipFile, exceptions
    from py7zr.io import BytesIOFactory

    try:
        with SevenZipFile(path, mode="r") as archive:
            entries = {}
            for item in archive.list():
                name = _file_name(item.filename, item.is_directory)
                if name is None:
                    continue
                if name in entries:
                    raise ValueError("Duplicate file")
                entries[name] = item
            files = set(entries)
            marker = _manifest(files, incremental)
            if marker:
                item = entries[marker]
                if not item.is_file or item.is_symlink or not item.uncompressed:
                    raise ValueError("Invalid manifest")
                factory = BytesIOFactory(limit=item.uncompressed)
                archive.extract(targets=[item.filename], factory=factory)
                _check_manifest(factory.get(marker.as_posix()).read(), marker, files)
                archive.reset()
            checkpoint()
            if archive.testzip() is not None:
                raise ValueError("Invalid 7-Zip contents")
    except (
        exceptions.ArchiveError,
        exceptions.PasswordRequired,
        exceptions.AbsolutePathError,
        struct.error,
        KeyError,
        IndexError,
    ) as exc:
        raise ValueError("Invalid 7-Zip contents") from exc


def validate_staged_archive(
    path: Path,
    *,
    incremental: bool = False,
    checkpoint: Callable[[], None] = lambda: None,
) -> VerifiedArchive:
    """Verify a private copy, normalizing a 7-Zip SFX to an ordinary 7z file."""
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
            with seven_payload(path, checkpoint) as payload:
                _check_seven(payload, incremental, checkpoint)
                if payload != path:
                    checkpoint()
                    payload.replace(path)
            extension = ".7z"
    except (
        TypeError,
        tarfile.TarError,
        zipfile.BadZipFile,
        gzip.BadGzipFile,
        lzma.LZMAError,
        zlib.error,
        EOFError,
        RuntimeError,
    ) as exc:
        raise ValueError("Invalid archive") from exc
    checkpoint()
    return VerifiedArchive(path, extension)
