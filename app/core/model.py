"""Public value types. No QObject, native handle or process-global settings."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Phase(StrEnum):
    IDLE = "idle"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    FINISHING = "finishing"


class Outcome(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


class CoreError(RuntimeError):
    """An error with a stable code and public, non-sensitive detail."""

    def __init__(self, code: str, detail: str = "", **data: Any):
        super().__init__(detail or code)
        self.code = code
        self.data = data


@dataclass(frozen=True, slots=True)
class RunMode:
    """Full sequence by default. A single task bypasses rules and counters."""

    task_id: str | None = None
    start_from: str | None = None

    def __post_init__(self):
        if self.task_id is not None and self.start_from is not None:
            raise ValueError("Choose either task_id or start_from")
        if self.task_id == "" or self.start_from == "":
            raise ValueError("Empty task ID")


@dataclass(frozen=True, slots=True)
class Event:
    kind: str
    config_id: str
    run_id: str | None
    seq: int
    task_id: str | None
    data: dict[str, Any] = field(default_factory=dict, repr=False)
    # Requested once, before the device is released. Never part of a CLI payload.
    image: bytes | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Interaction:
    config_id: str
    run_id: str
    request_id: str
    identity: dict[str, str]
    kind: str = "trust_resource"


@dataclass(frozen=True, slots=True)
class Status:
    config_id: str
    phase: Phase = Phase.IDLE
    run_id: str | None = None
    task_id: str | None = None
    started_at: float | None = None
    task_started_at: float | None = None


@dataclass(frozen=True, slots=True)
class TaskResult:
    task_id: str
    name: str
    outcome: Outcome
    code: str = ""
    elapsed: float = 0
    native_outcome: str | None = None


@dataclass(frozen=True, slots=True)
class RunResult:
    config_id: str
    run_id: str
    mode: RunMode
    outcome: Outcome
    tasks: tuple[TaskResult, ...]
    started: bool
    elapsed: float
    code: str = ""
    detail: str = ""
    stop_requested: bool = False
    save_errors: tuple[str, ...] = ()
    cleanup_errors: tuple[str, ...] = ()
    device: dict[str, Any] = field(default_factory=dict, repr=False)
    completed_all_tasks: bool = False

    @property
    def ok(self) -> bool:
        return (
            self.outcome in (Outcome.SUCCEEDED, Outcome.SKIPPED)
            and not self.save_errors
            and not self.cleanup_errors
        )
