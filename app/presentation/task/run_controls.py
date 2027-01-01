"""The task page renders one snapshot of the desktop, including background runs."""

import asyncio
import logging
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal, Slot

from app.desktop.contracts import RuntimeSnapshot, RuntimeState, StartResult

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RunControlsState:
    config_id: str
    action: str
    enabled: bool
    reason: str
    editable: bool
    can_manage_configs: bool
    running: frozenset[str]

    def can_select(self, target: str) -> bool:
        return self.can_manage_configs or target in self.running


def derive_run_controls(
    snapshot: RuntimeSnapshot, pending: frozenset[tuple[str, str]] = frozenset()
) -> RunControlsState:
    key, phase = snapshot.config_id, snapshot.phase
    active = phase not in (RuntimeState.IDLE, RuntimeState.FAILED)
    occupied = key in snapshot.running
    free = snapshot.multi or not snapshot.running
    action = "stop" if active else "start"
    if not key:
        reason = "missing"
    elif active != occupied or phase in (RuntimeState.STOPPING, RuntimeState.FINISHING):
        reason = "finishing"
    elif (key, action) in pending or (key, "restart") in pending:
        reason = "pending"
    elif active:
        reason = ""
    else:
        reason = snapshot.unavailable or ("" if free else "single_instance")
    return RunControlsState(
        key,
        action,
        not reason,
        reason,
        bool(key) and not (active or occupied or snapshot.editing_blocked),
        not snapshot.editing_blocked and (snapshot.multi or (free and not active)),
        snapshot.running,
    )


class RunControlsViewModel(QObject):
    changed = Signal(object)
    rejected = Signal(str, str)

    def __init__(self, runtime, signals, parent=None):
        super().__init__(parent)
        self._runtime = runtime
        self._signals = signals
        self._pending: dict[tuple[str, str], asyncio.Task] = {}
        self.state: RunControlsState | None = None
        self._bound = False

    def bind(self):
        if not self._bound:
            self._signals.active_runtime_changed.connect(self.refresh)
            self._signals.config_changed.connect(self.refresh)
            self._signals.runtime_state_changed.connect(self.refresh)
            self._signals.mode_changed.connect(self.refresh)
            self._bound = True
        self.refresh()

    @Slot()
    def refresh(self) -> RunControlsState:
        updated = derive_run_controls(
            self._runtime.snapshot(), frozenset(self._pending)
        )
        if self.state != updated:
            self.state = updated
            self.changed.emit(updated)
        # A synchronous listener may have switched the active configuration.
        assert self.state is not None
        return self.state

    @Slot()
    def click(self):
        shown = self.state
        state = self.refresh()
        if not state.enabled or not shown or not shown.enabled:
            return None
        key = (state.config_id, state.action)
        if (shown.config_id, shown.action) != key:
            return None
        if state.action == "start":
            return self._submit(
                key,
                lambda: self._runtime.request_start(state.config_id, clear_logs=True),
            )
        return self._submit(key, self._runtime.stop)

    def start(self, target=None, task_id=None, from_here=False):
        """Home, hotkeys and the context menu keep the existing logs."""
        state = self.refresh()
        if target is not None and state.config_id != target.config_id:
            return None
        if not state.enabled or state.action != "start":
            if state.reason != "pending":
                self.rejected.emit(state.config_id, state.reason or "running")
            return None
        return self._submit(
            (state.config_id, "start"),
            lambda: self._runtime.request_start(
                state.config_id,
                None if from_here else task_id,
                start_task_id=task_id if from_here else None,
                target=target,
            ),
        )

    def restart(self, target):
        state = self.refresh()
        if state.config_id != target.config_id or not state.enabled:
            return None
        return self._submit(
            (target.config_id, "restart"), lambda: self._runtime.restart(target)
        )

    def stop(self):
        state = self.refresh()
        if state.enabled and state.action == "stop":
            return self._submit((state.config_id, "stop"), self._runtime.stop)
        return None

    def _submit(self, key, factory):
        try:
            command = factory()
            task = asyncio.create_task(command)
        except Exception:
            logger.exception("Could not submit desktop command")
            self.rejected.emit(key[0], "failed")
            return None
        self._pending[key] = task
        task.add_done_callback(lambda done: self._finished(key, done))
        self.refresh()
        return task

    def _finished(self, key, done):
        self._pending.pop(key, None)
        try:
            result = done.result()
        except asyncio.CancelledError:
            result = None
        except Exception:
            logger.exception("Desktop command failed")
            result = StartResult(key[0], False, "failed")
        # The desktop owns the command even when its page has been destroyed.
        if not self._bound:
            return
        self.refresh()
        if (
            isinstance(result, StartResult)
            and not result.accepted
            and not result.notified
        ):
            self.rejected.emit(result.config_id, result.reason)

    @Slot()
    def unbind(self):
        if self._bound:
            self._bound = False
            from shiboken6 import isValid

            if not isValid(self._signals):
                return
            self._signals.active_runtime_changed.disconnect(self.refresh)
            self._signals.config_changed.disconnect(self.refresh)
            self._signals.runtime_state_changed.disconnect(self.refresh)
            self._signals.mode_changed.disconnect(self.refresh)
