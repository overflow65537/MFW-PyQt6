"""Immutable values crossing the desktop/presentation boundary."""

from dataclasses import dataclass
from enum import StrEnum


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
