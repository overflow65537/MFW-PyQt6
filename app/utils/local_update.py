"""更新操作的独立工作目录和外部安装器交接。"""

from __future__ import annotations

import json
import logging
import re
import shutil
import tarfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from app.core.config.locks import write_lock
from app.update.archives import VerifiedArchive, validate_staged_archive
from app.utils.archive_seven import path_readable_by_py7zr

logger = logging.getLogger(__name__)

_METADATA = "update_metadata.json"


@dataclass(frozen=True, slots=True)
class PendingUpdate:
    package: Path
    metadata: dict


class Staging:
    """Only the operation that created a directory is allowed to dispose of it."""

    def __init__(self, operation_id: str):
        if not re.fullmatch(r"[0-9a-f]{32}", operation_id):
            raise ValueError("Invalid update operation ID")
        self.directory = Path.cwd() / "update" / "staging" / operation_id
        self.recovery: Path | None = None

    def __enter__(self):
        self.directory.mkdir(parents=True, exist_ok=False)
        return self

    def __exit__(self, *_):
        if (
            self.recovery
            or (self.directory / "previous").exists()
            and (self.directory / "ready").exists()
        ):
            logger.error("需要手动恢复，保留更新目录 %s", self.directory)
            return
        try:
            shutil.rmtree(self.directory)
        except OSError:
            logger.exception("无法清理本次更新目录 %s", self.directory)


def path_is_update_archive_readable(path: Path | str) -> bool:
    """Lightweight drag-over check. Staged contents are checked again before use."""
    path = Path(path)
    if not path.is_file():
        return False
    if path.suffix.lower() in {".zip", ".exe"} and zipfile.is_zipfile(path):
        return True
    if path.name.lower().endswith((".tgz", ".tar.gz")):
        return tarfile.is_tarfile(path)
    return path.suffix.lower() in {".7z", ".exe"} and path_readable_by_py7zr(path)


def local_update_package_dir() -> Path:
    return Path.cwd() / "update" / "new_version"


def write_local_update_metadata(
    download_dir: Path,
    *,
    source: str,
    mode: str,
    version: str | None,
    attempts: int,
    package_name: str,
) -> Path:
    data = {
        "source": source,
        "mode": mode,
        "version": str(version or ""),
        "package_name": package_name,
        "download_time": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "attempts": attempts,
    }
    metadata_path = download_dir / _METADATA
    metadata_path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return metadata_path


def _read_pair(directory: Path) -> PendingUpdate | None:
    try:
        with (directory / _METADATA).open(encoding="utf-8") as stream:
            metadata = json.load(stream)
        if not isinstance(metadata, dict):
            return None
        name = metadata.get("package_name") or "update.zip"
        if not isinstance(name, str) or Path(name).name != name or name == _METADATA:
            return None
        package = directory / name
        if (
            package.resolve().parent != directory.resolve()
            or not path_is_update_archive_readable(package)
        ):
            return None
        metadata["attempts"] = int(metadata.get("attempts", 0) or 0)
        return PendingUpdate(package, metadata)
    except (OSError, ValueError, TypeError):
        return None


def pending_update() -> PendingUpdate | None:
    destination = local_update_package_dir()
    if not destination.parent.is_dir():
        return None
    with write_lock(destination):
        if not destination.exists():
            # A process can die between the two renames. Only an untouched
            # candidate beside a backup means the second rename did not commit.
            staged = destination.parent / "staging"
            backups = [
                path
                for path in staged.glob("*/previous")
                if (path.parent / "ready").is_dir() and _read_pair(path)
            ]
            if len(backups) == 1:
                backups[0].rename(destination)
            elif backups:
                raise OSError(
                    f"Several pending backups require manual recovery in {staged}"
                )
        if destination.is_symlink():
            raise OSError(f"Unexpected installation directory: {destination}")
        pending = _read_pair(destination)
        if pending and pending.metadata["attempts"] >= 2:
            pending.package.unlink()
            (destination / _METADATA).unlink()
            raise AttemptsExceeded
        return pending


class AttemptsExceeded(Exception):
    """The external installer left the same package behind twice."""


def take_updater_error() -> str:
    """Consume one external-updater failure on startup, independently of any view."""
    path = Path.cwd() / "update" / "update_error.json"
    if not path.parent.is_dir():
        return ""
    with write_lock(path):
        if not path.is_file() or path.is_symlink():
            return ""
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(payload, dict) and isinstance(payload.get("error"), str):
                return payload["error"]
        except ValueError:
            logger.warning("更新器错误文件不是有效的 JSON")
        finally:
            path.unlink(missing_ok=True)
        return ""


def handoff(
    staging: Staging,
    package: Path | VerifiedArchive,
    *,
    source: str,
    mode: str,
    version: str | None,
    attempts: int = 0,
    cancelled: Callable[[], bool] | None = None,
) -> Path | None:
    """Publish a verified package and its metadata with a directory swap."""
    path = package.path if isinstance(package, VerifiedArchive) else package
    if path.is_symlink() or path.parent.resolve() != staging.directory.resolve():
        raise ValueError("Only a staged package can be published")
    archive = (
        package
        if isinstance(package, VerifiedArchive)
        else validate_staged_archive(path, incremental=mode == "hotfix")
    )
    package = archive.path
    ready = staging.directory / "ready"
    ready.mkdir()
    name = "update" + archive.extension
    package.rename(ready / name)
    write_local_update_metadata(
        ready,
        source=source,
        mode=mode,
        version=version,
        attempts=attempts,
        package_name=name,
    )
    candidate = _read_pair(ready)
    if (
        not candidate
        or candidate.metadata.get("package_name") != name
        or candidate.metadata.get("version") != str(version or "")
        or candidate.metadata.get("mode") != mode
        or candidate.metadata.get("source") != source
        or candidate.metadata.get("attempts") != attempts
    ):
        raise ValueError("Invalid update metadata")
    destination = local_update_package_dir()
    previous = staging.directory / "previous"
    with write_lock(destination):
        if cancelled and cancelled():
            return None
        if destination.exists():
            if (
                destination.is_symlink()
                or not destination.is_dir()
                or any(child.is_dir() for child in destination.iterdir())
            ):
                raise OSError(f"Unexpected installation directory: {destination}")
            destination.rename(previous)
        try:
            ready.rename(destination)
        except BaseException:
            if previous.exists():
                try:
                    previous.rename(destination)
                except OSError as exc:
                    staging.recovery = previous
                    raise OSError(f"Unable to restore {previous}") from exc
            raise
    return destination / name


def stage_local_update_package(
    source_path: Path | str,
    *,
    version: str | None = None,
    operation_id: str | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> Path | None:
    with Staging(operation_id or uuid4().hex) as staging:
        return stage_local(
            staging, Path(source_path), version=version, cancelled=cancelled
        )


def stage_local(
    staging: Staging,
    source: Path,
    *,
    version: str | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> Path | None:
    if not source.is_file():
        raise FileNotFoundError(f"update package not found: {source}")
    if not path_is_update_archive_readable(source):
        raise ValueError(f"unsupported update archive: {source.name}")
    package = staging.directory / "incoming"
    shutil.copy2(source, package)
    if cancelled and cancelled():
        return None
    return handoff(
        staging,
        package,
        source="local",
        mode="full",
        version=version,
        cancelled=cancelled,
    )
