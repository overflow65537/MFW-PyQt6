"""Source selection has no access to credentials, settings or transport."""

import re
from urllib.parse import urlsplit

from packaging.version import InvalidVersion, Version

from .models import (
    Origin,
    Problem,
    Stage,
    UpdateFailure,
    UpdateQuery,
    UpdateRequest,
    UpdateSource,
)


def repository_name(address: str) -> str:
    """Accept a public GitHub repository URL or owner/repo, never an arbitrary host."""
    try:
        url = urlsplit(address.strip())
    except ValueError:
        return ""
    if (url.scheme or url.netloc) and (
        url.scheme not in {"https", "http"} or url.netloc.lower() != "github.com"
    ):
        return ""
    path = url.path.strip("/")
    if url.netloc:
        # Some interfaces link to a release or a branch inside the repository.
        parts = path.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            return ""
        if len(parts) > 2 and parts[2] in {"releases", "tree"}:
            path = "/".join(parts[:2])
    path = path.removesuffix(".git")
    if not re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+", path):
        return ""
    if path.split("/")[1] in {".", ".."}:
        return ""
    return path


def allow_mirror(query: UpdateQuery) -> bool:
    return not query.force_github and bool(query.rid.strip())


def check_origins(query: UpdateQuery) -> tuple[Origin, ...]:
    return _origins(query, allow_mirror(query))


def download_origins(request: UpdateRequest) -> tuple[Origin, ...]:
    if request.target.source == UpdateSource.DROP:
        return ()
    return _origins(
        request.query, allow_mirror(request.query) and bool(request.cdk.strip())
    )


def _origins(query: UpdateQuery, mirror: bool) -> tuple[Origin, ...]:
    github = (Origin.GITHUB,) if query.repository else ()
    return (Origin.MIRROR, *github) if mirror else github


def can_fallback(failure: UpdateFailure) -> bool:
    return (
        failure.origin == Origin.MIRROR
        and failure.stage != Stage.INSTALL
        and failure.problem
        in {
            Problem.NETWORK,
            Problem.BAD_RESPONSE,
            Problem.NO_PACKAGE,
            Problem.BAD_ARCHIVE,
            Problem.CHECKSUM,
        }
    )


def is_current(local: str, remote: str) -> bool:
    """Do not downgrade when a release channel lags the installed build."""
    if local == remote:
        return True
    try:
        return Version(remote) <= Version(local)
    except InvalidVersion:
        # Custom project tags have no ordering contract.
        return False
