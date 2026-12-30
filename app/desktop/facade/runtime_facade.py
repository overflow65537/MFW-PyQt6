"""Active editor selection is read once, when the user issues a command."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from app.desktop.contracts import RuntimeSnapshot, StartResult
from app.desktop.instances import InstanceManager
from app.desktop.runtime_context import RuntimeContext
from app.desktop.signals import RuntimeSignals
from app.utils.notice import send_thread


@dataclass(frozen=True, slots=True)
class Preview:
    subscribe: Callable
    unsubscribe: Callable
    click: Callable


class RuntimeFacade:
    def __init__(
        self, context_provider: Callable[[], RuntimeContext], manager: InstanceManager,
        *, manual_check: Callable | None = None,
    ):
        self._context_provider = context_provider
        self._manager = manager
        self._manual_check = manual_check

    @property
    def context(self) -> RuntimeContext:
        return self._context_provider()

    @property
    def config_id(self) -> str:
        return self.context.config_id

    @property
    def events(self) -> RuntimeSignals:
        return self.context.events

    @property
    def logs(self):
        return self.context.logs

    @property
    def monitor(self):
        return self.context.monitor

    def preview(self):
        context = self.context
        return Preview(context.subscribe, context.unsubscribe, context.core.click)

    def set_preview_fps(self, fps: int) -> None:
        self._manager.set_preview_fps(fps)

    def clear_logs(self) -> None:
        self.logs.clear()

    @property
    def is_running(self) -> bool:
        return self.context.is_running

    @property
    def current_running_task_id(self) -> str | None:
        return self.context.current_task

    def task_status(self, task_id: str) -> str | None:
        return self.context.statuses.get(task_id)

    def snapshot(self) -> RuntimeSnapshot:
        return self._manager.snapshot(self.config_id)

    def can_change_modes(self) -> bool:
        return self._manager.can_change_modes()

    def set_multi_instance(self, enabled: bool) -> bool:
        return self._manager.set_multi_instance(enabled)

    def enable_multi_resource(self, migrate: Callable[[], None]) -> bool:
        return self._manager.enable_multi_resource(migrate)

    def request_start(
        self, config_id: str, task_id: str | None = None, *,
        start_task_id: str | None = None, clear_logs: bool = False, target=None,
    ):
        rejection = self._check_manual(config_id, task_id or start_task_id, target)
        if rejection is not None:
            async def rejected():
                return rejection
            return rejected()
        return self._manager.start_result(
            config_id, task_id, start_task_id=start_task_id, clear_logs=clear_logs
        )

    def _check_manual(self, key, task_id=None, target=None):
        if not key or key != self.config_id:
            return StartResult(key, False, "missing")
        if self._manual_check:
            return self._manual_check(key, task_id, target)
        return None

    def run(
        self,
        task_id: str | None = None,
        *,
        start_task_id: str | None = None,
        clear_logs: bool = False,
    ):
        key = self.config_id
        rejection = self._check_manual(key, task_id or start_task_id)
        if rejection is not None:
            async def rejected():
                return False
            return rejected()
        return self._manager.start(
            key, task_id, start_task_id=start_task_id, clear_logs=clear_logs
        )

    def restart(self):
        """Restart only the run selected at click time, after its cleanup finishes."""
        context = self.context
        run = context.run_task

        rejection = self._check_manual(context.config_id)

        async def restart_selected():
            if rejection is not None:
                return False
            if run is not None and context.run_task is run:
                await context.stop(manual=True)
                await asyncio.shield(run)
            if context.retired or context.is_running:
                return False
            return await self._manager.start(context.config_id)

        return restart_selected()

    def stop(self, *, manual: bool = True):
        context = self.context
        run = context.run_task

        async def stop_selected():
            if not run or context.run_task is not run:
                return False
            return await context.stop(manual=manual)

        return stop_selected()

    def set_confirmation_handler(self, prompt):
        self._manager.prompt = prompt

    def submit_resource_run_confirmation(self, info: dict, accepted: bool) -> bool:
        return self._manager.answer(info, accepted)

    @staticmethod
    def stop_notification_thread(timeout_ms: int = 5000):
        if send_thread.isRunning():
            while send_thread.isRunning() and not send_thread.wait_until_idle(timeout_ms / 1000):
                continue
            while not send_thread.stop(timeout_ms):
                continue
