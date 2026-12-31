"""Immutable values crossing the desktop/presentation boundary."""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class RuntimeState(StrEnum):
    IDLE = "idle"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    FINISHING = "finishing"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class RuntimeSnapshot:
    config_id: str
    phase: RuntimeState = RuntimeState.IDLE
    running: frozenset[str] = frozenset()
    multi: bool = False
    unavailable: str = ""
    editing_blocked: bool = False


@dataclass(frozen=True, slots=True)
class StartResult:
    """Admission to one run. Completion arrives through the runtime's events."""

    config_id: str
    accepted: bool
    reason: str = ""
    notified: bool = False

    def __bool__(self):
        return self.accepted


@dataclass(frozen=True, slots=True)
class EditorTarget:
    """A single editor lifetime. Selecting A again creates a different target."""

    config_id: str
    revision: int


@dataclass(frozen=True, slots=True)
class ConfigTemplate:
    """Stable bundle and preset keys, separate from localized display labels."""

    bundle: str
    path: Path
    version: str
    presets: tuple[tuple[str, str], ...]
    controller: str = ""


@dataclass(frozen=True, slots=True)
class FormTarget:
    editor: EditorTarget
    task_id: str
    selection: int
    controller: str
    resource: str


@dataclass(frozen=True, slots=True)
class FormField:
    """Alternating option names and cases, followed by the optional input key."""

    path: tuple[str, ...]
    part: str = ""
    kind: str = ""
    secret: bool = False
    area: str = "task"

    @property
    def label(self) -> str:
        return " / ".join(filter(None, (*self.path, self.part)))


@dataclass(frozen=True, slots=True)
class ControllerProfile:
    name: str
    label: str
    kind: str
    description: str
    icon: str
    requires_admin: bool
    defaults: dict
    fields: tuple[str, ...]
    advanced: tuple[str, ...]
    class_regex: str = ""
    window_regex: str = ""
    title_regex: str = ""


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
