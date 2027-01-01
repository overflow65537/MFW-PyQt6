"""GUI-only orchestration. All methods except executor shutdown run on qasync."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from contextlib import contextmanager

from app.common.config import cfg
from app.core.config.locks import ConfigBusy
from app.core.config.repository import JsonConfigRepository
from app.core.model import Interaction
from app.core.runner.executors import ExecutionPools
from app.desktop.contracts import RuntimeSnapshot, RuntimeState, StartResult
from app.desktop.runtime_context import RuntimeContext
from app.desktop.runtime_logs import LogImageEncoder
from app.utils.logger import logger


class InstanceManager:
    def __init__(
        self,
        repo: JsonConfigRepository,
        view_signals,
        *,
        activate: Callable[[str], bool],
        refresh: Callable[[str], None],
    ):
        self.repo = repo
        self.root = repo.main_config_path.parent.parent
        self.pools = ExecutionPools()
        self.log_encoder = LogImageEncoder()
        self.activate = activate
        self.refresh = refresh
        self._signals = view_signals
        self._contexts: dict[str, RuntimeContext] = {}
        self._dialog = asyncio.Lock()
        self.prompt: Callable[[dict], Callable[[], None] | None] | None = None
        self._request: tuple[Interaction, asyncio.Future] | None = None
        self._awake: set[str] = set()
        self._stopping = 0
        self._shutdown: asyncio.Task | None = None
        self._shutdown_requested = False
        self._exiting = False
        self.migrating = False
        self.editing_blocked = False

    @property
    def closing(self):
        return self._shutdown_requested or self._shutdown is not None or self._exiting

    def begin_shutdown(self):
        if not self._shutdown_requested:
            self._shutdown_requested = True
            self._signals.mode_changed.emit()

    def get(self, config_id: str) -> RuntimeContext:
        context = self._contexts.get(config_id)
        if context is None:
            if self.closing:
                raise RuntimeError("Desktop is closing")
            context = RuntimeContext(config_id, self)
            self._contexts[config_id] = context
            context.events.display.connect(
                lambda channel, text: self._signals.runtime_message.emit(config_id, channel, text)
            )
            context.state_changed.connect(
                lambda state: self._signals.runtime_state_changed.emit(config_id, state)
            )
        return context

    def state(self, config_id: str) -> RuntimeState:
        context = self._contexts.get(config_id)
        return context.state if context else RuntimeState.IDLE

    def running(self) -> list[str]:
        return [key for key, c in self._contexts.items() if c.is_running]

    def set_preview_fps(self, fps: int) -> None:
        for context in self._contexts.values():
            context.core.set_preview_fps(fps)

    def in_use(self, key):
        c = self._contexts.get(key)
        return c is not None and (c.is_running or c.monitoring)

    def discard(self, config_id):
        if self.in_use(config_id):
            raise RuntimeError("Cannot delete a live instance")
        context = self._contexts.pop(config_id, None)
        if context is not None:
            context.retired = True
            context.logs.close()
            context.deleteLater()

    def reserve_exit(self, key) -> bool:
        if self.closing or any(
            c.monitoring or (c.config_id != key and c.is_running)
            for c in self._contexts.values()
        ):
            return False
        self._exiting = True
        self._signals.mode_changed.emit()
        return True

    def release_exit(self):
        self._exiting = False
        self._signals.mode_changed.emit()

    def snapshot(self, config_id: str) -> RuntimeSnapshot:
        """Reading a background indicator must never create a new instance."""
        context = self._contexts.get(config_id)
        unavailable = ""
        if self.closing or self._stopping:
            unavailable = "closing"
        elif self.migrating:
            unavailable = "migrating"
        elif context and not context.reusable:
            unavailable = "restart_required"
        return RuntimeSnapshot(
            config_id, self.state(config_id), frozenset(self.running()),
            bool(cfg.get(cfg.multi_instance_enabled)), unavailable, self.editing_blocked,
        )

    def can_manage_configs(self) -> bool:
        return not (self.closing or self.migrating or self.editing_blocked) and (
            cfg.get(cfg.multi_instance_enabled) or not self.running()
        )

    def can_change_modes(self) -> bool:
        return not (self.running() or self.migrating or self._stopping or self.closing)

    def set_multi_instance(self, enabled: bool) -> bool:
        # Runs and preference writes are serialized on the qasync thread.
        if not self.can_change_modes():
            return False
        cfg.set(cfg.multi_instance_enabled, bool(enabled))
        return True

    @contextmanager
    def migrating_resources(self):
        if not self.can_change_modes() or any(c.monitoring for c in self._contexts.values()):
            raise ConfigBusy("Stop tasks and previews before migrating resources")
        self.migrating = True
        self._signals.mode_changed.emit()
        try:
            yield
        finally:
            self.migrating = False
            self._signals.mode_changed.emit()

    async def start(self, config_id, task_id=None, **kwargs) -> bool:
        """Keep boolean admission semantics for IPC, schedules and post actions."""
        return (await self.start_result(config_id, task_id, **kwargs)).accepted

    async def start_result(
        self,
        config_id,
        task_id=None,
        *,
        start_task_id=None,
        clear_logs=False,
        activate_ui=False,
    ) -> StartResult:
        snapshot = self.snapshot(config_id)
        reason = snapshot.unavailable
        if not reason:
            if not config_id or config_id not in self.repo.list_configs() or not self.repo.config_path(config_id).is_file():
                reason = "missing"
            elif config_id in snapshot.running:
                reason = "running"
            elif not snapshot.multi and snapshot.running:
                reason = "single_instance"
        if reason:
            return StartResult(config_id, False, reason)
        # No await between checking the mode and reserving the slot in start().
        result = await self.get(config_id).start(
            task_id, start_task_id=start_task_id, clear_logs=clear_logs
        )
        if activate_ui and result.accepted and not self.closing:
            self.activate(config_id)
        return result

    async def confirm(self, request: Interaction) -> bool | None:
        """Serialize dialogs, never their runs. Stop cancels even a queued request."""
        async with self._dialog:
            if self.closing:
                return None
            answer = asyncio.get_running_loop().create_future()
            self._request = (request, answer)
            dismiss = None
            try:
                if self.prompt is None:
                    return None
                dismiss = self.prompt(
                    {
                        **request.identity,
                        "config_id": request.config_id,
                        "run_id": request.run_id,
                        "request_id": request.request_id,
                    }
                )
                return await answer
            finally:
                self._request = None
                if dismiss:
                    dismiss()

    def answer(self, info: dict, accepted: bool) -> bool:
        if self._request is None:
            return False
        request, answer = self._request
        if answer.done() or any(
            info.get(k) != getattr(request, k)
            for k in ("config_id", "run_id", "request_id")
        ):
            return False
        answer.set_result(accepted is True)
        return True

    def awake(self, key, enabled):
        before = bool(self._awake)
        if enabled:
            self._awake.add(key)
        else:
            self._awake.discard(key)
        if before == bool(self._awake) or sys.platform != "win32":
            return
        try:
            import ctypes

            # SetThreadExecutionState applies to the calling (GUI) thread.
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | int(enabled))
        except Exception:
            logger.exception("Could not update execution state")

    async def stop(self, config_id, *, manual=True):
        context = self._contexts.get(config_id)
        if not context or not context.is_running:
            return False
        return await context.stop(manual=manual)

    async def stop_all(self, *, manual=False, timeout=None) -> list[str]:
        """Stop our sessions, allowing a later IPC restart. Never cancel a native wait."""
        self._stopping += 1
        self._signals.mode_changed.emit()
        try:
            contexts = [c for c in self._contexts.values() if c.is_running]
            results = await asyncio.gather(
                *(c.stop(manual=manual) for c in contexts), return_exceptions=True
            )
            for c, error in zip(contexts, results):
                if isinstance(error, BaseException):
                    logger.error("Could not stop %s: %s", c.config_id, error)
            pending = {c.run_task: c.config_id for c in contexts if c.run_task}
            if not pending:
                return []
            _, left = await asyncio.wait(pending, timeout=timeout)
            return [key for task, key in pending.items() if task in left]
        finally:
            self._stopping -= 1
            self._signals.mode_changed.emit()

    async def _close(self):
        contexts = tuple(self._contexts.values())
        results = await asyncio.gather(
            *(c.close() for c in contexts), return_exceptions=True
        )
        for c, error in zip(contexts, results):
            if isinstance(error, BaseException):
                logger.error("Failed to close %s: %s", c.config_id, error)
        if any(isinstance(result, BaseException) for result in results):
            raise RuntimeError("Some configurations did not close")
        await self.log_encoder.close()
        await asyncio.to_thread(self.pools.close)

    async def close(self, timeout: float | None = None) -> list[str]:
        if self._shutdown is None:
            self._shutdown = asyncio.create_task(self._close())
            self._signals.mode_changed.emit()
        if not self._shutdown.done():
            _, pending = await asyncio.wait([self._shutdown], timeout=timeout)
            if pending:
                return [key for key, c in self._contexts.items() if not c.closed]
        try:
            self._shutdown.result()
        except Exception:
            self._shutdown_requested = True
            self._shutdown = None
            raise
        return []
