"""Immutable inputs and safe-to-publish outcomes for one update operation."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from app.utils.network_errors import NetworkErrorCategory


class UpdateKind(StrEnum):
    APPLICATION = "application"
    PROJECT = "project"
    BUNDLE = "bundle"


class UpdateSource(StrEnum):
    CHECK = "check"
    MANUAL = "manual"
    STARTUP = "startup"
    RESET = "reset"
    DROP = "drop"


class UpdateOutcome(StrEnum):
    CURRENT = "current"
    AVAILABLE = "available"
    APPLIED = "applied"
    RESTART = "restart"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class UpdateTarget:
    operation_id: str
    source: UpdateSource
    kind: UpdateKind
    config_id: str
    name: str
    directory: Path
    project: str
    version: str
    batch_id: str = ""


@dataclass(frozen=True, slots=True)
class UpdateResult:
    target: UpdateTarget
    outcome: UpdateOutcome
    message: str = ""
    version: str = ""
    release_note: str = ""
    recovery: Path | None = None
    origin: Origin | None = None
    failures: tuple[UpdateFailure, ...] = ()
    cdk_status: CdkStatus | None = None
    stale: bool = False


@dataclass(frozen=True, slots=True)
class UpdateBatch:
    batch_id: str
    kind: UpdateKind
    source: UpdateSource
    results: tuple[UpdateResult, ...]
    skipped: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class UpdateProgress:
    target: UpdateTarget
    active: bool = False
    cancelling: bool = False
    received: int = 0
    total: int = 0
    attempt: int = 0
    origin: Origin | None = None
    stage: Stage | None = None


class Origin(StrEnum):
    MIRROR = "mirror"
    GITHUB = "github"


class Stage(StrEnum):
    CONFIG = "config"
    RELEASE = "release"
    PACKAGE = "package"
    DOWNLOAD = "download"
    VERIFY = "verify"
    INSTALL = "install"


class CdkState(StrEnum):
    UNSET = "unset"
    UNREADABLE = "unreadable"
    UNKNOWN = "unknown"
    VALID = "valid"
    EXPIRED = "expired"
    INVALID = "invalid"
    QUOTA = "quota"
    MISMATCH = "mismatch"
    BLOCKED = "blocked"


@dataclass(frozen=True, slots=True)
class CdkStatus:
    revision: int
    rid: str
    state: CdkState
    code: int | None = None
    expires: int | None = None


@dataclass(frozen=True, slots=True)
class UpdateQuery:
    """Non-secret inputs used to deduplicate checks and invalidate display state."""

    rid: str = ""
    repository: str = ""
    force_github: bool = False
    channel: str = "stable"
    os: str = ""
    arch: str = ""
    multiplatform: bool = False
    revision: int = 0


@dataclass(frozen=True, slots=True)
class UpdateRequest:
    target: UpdateTarget
    query: UpdateQuery = UpdateQuery()
    resource_paths: tuple[str, ...] = ()
    local_package: Path | None = None
    cdk: str = field(default="", repr=False)
    cdk_unreadable: bool = False
    token: str = field(default="", repr=False)
    proxy: str = field(default="", repr=False)
    verify_ssl: bool = True
    renamed_executable: bool = False

    @property
    def needs_full_tree(self) -> bool:
        return (
            self.target.source == UpdateSource.RESET
            or self.target.kind == UpdateKind.BUNDLE
            or self.renamed_executable
        )

    @property
    def cache_key(self):
        target = self.target
        return target.kind, target.directory, target.project, target.version, self.query


@dataclass(frozen=True, slots=True)
class ReleaseInfo:
    origin: Origin
    version: str
    note: str = ""


@dataclass(frozen=True, slots=True)
class DownloadPlan:
    release: ReleaseInfo
    url: str = field(repr=False)
    in_place: bool = False
    incremental: bool = False
    sha256: str = ""
    size: int | None = None


class Problem(StrEnum):
    NO_REPOSITORY = "no_repository"
    NO_CREDENTIAL_OR_REPOSITORY = "no_credential_or_repository"
    NETWORK = "network"
    BAD_RESPONSE = "bad_response"
    TAG_UNAVAILABLE = "tag_unavailable"
    NO_PACKAGE = "no_package"
    BAD_ARCHIVE = "bad_archive"
    CHECKSUM = "checksum"
    BUSY = "busy"
    DISK = "disk"
    RESOURCE_LOAD = "resource_load"
    INSTALL = "install"


@dataclass(frozen=True, slots=True)
class UpdateFailure:
    origin: Origin | None
    stage: Stage
    problem: Problem
    category: NetworkErrorCategory | None = None
    http_status: int | None = None
    code: int | None = None
    version: str = ""
    errno: int | None = None
