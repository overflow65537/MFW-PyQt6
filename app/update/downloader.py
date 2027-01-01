"""Download one candidate into a private staging directory. No installation or retry."""

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

from app.update.archives import VerifiedArchive, validate_staged_archive
from app.utils.network_errors import MIRROR_CODE_TO_CATEGORY, NetworkErrorCategory

from .models import DownloadPlan, Origin, Problem, Stage, UpdateFailure
from .transport import HttpClient, UpdateError, require_success


def _size(value) -> int:
    try:
        return max(0, int(value))
    except (ValueError, TypeError):
        return 0


def _json_error(response, origin: Origin) -> UpdateError:
    # Only consume a bounded prefix, even when a server mislabels a large file.
    prefix = next(response.iter_content(16384), b"")
    try:
        data = json.loads(prefix)
    except (ValueError, UnicodeError):
        data = None
    code = (
        data.get("code") if origin == Origin.MIRROR and isinstance(data, dict) else None
    )
    code = code if type(code) is int and code else None
    if not code:
        require_success(response, origin, Stage.DOWNLOAD)
    return UpdateError(
        UpdateFailure(
            origin,
            Stage.DOWNLOAD,
            Problem.BAD_RESPONSE,
            MIRROR_CODE_TO_CATEGORY.get(code, NetworkErrorCategory.RESPONSE_ERROR)
            if code is not None else NetworkErrorCategory.RESPONSE_ERROR,
            response.status_code,
            code,
        )
    )


def download(
    client: HttpClient,
    plan: DownloadPlan,
    directory: Path,
    *,
    progress: Callable[[int, int], None],
) -> Path:
    """Single stream, no range requests. The staging owner disposes of any partial file."""
    origin = plan.release.origin
    path = directory / "incoming"
    count = 0
    digest = hashlib.sha256() if plan.sha256 else None
    with client.open(origin, plan.url, stage=Stage.DOWNLOAD) as response:
        if "json" in response.headers.get("Content-Type", "").lower():
            raise _json_error(response, origin)
        require_success(response, origin, Stage.DOWNLOAD)
        length = _size(response.headers.get("Content-Length"))
        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            length = 0
        total = plan.size or length
        progress(0, total)
        with path.open("xb") as output:
            for chunk in response.iter_content(256 * 1024):
                client.checkpoint()
                if not chunk:
                    continue
                output.write(chunk)
                if digest:
                    digest.update(chunk)
                count += len(chunk)
                progress(count, total)
    client.checkpoint()
    if not count or (total and count != total) or (length and count != length):
        raise UpdateError(UpdateFailure(origin, Stage.DOWNLOAD, Problem.BAD_ARCHIVE))
    if digest and digest.hexdigest() != plan.sha256:
        raise UpdateError(UpdateFailure(origin, Stage.VERIFY, Problem.CHECKSUM))
    return path


def verify_package(
    plan: DownloadPlan, path: Path, checkpoint: Callable
) -> VerifiedArchive:
    try:
        archive = validate_staged_archive(
            path, incremental=plan.incremental, checkpoint=checkpoint
        )
        if plan.in_place and archive.extension not in (".zip", ".tar.gz"):
            raise ValueError("Incompatible hotfix format")
        return archive
    except ValueError:
        raise UpdateError(
            UpdateFailure(
                plan.release.origin,
                Stage.VERIFY,
                Problem.BAD_ARCHIVE,
            )
        ) from None
