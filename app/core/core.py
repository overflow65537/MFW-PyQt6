"""Public API for running one fixed configuration, independently of the host."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import ExitStack
import logging
from pathlib import Path

from app.core.config.locks import ConfigBusy, validate_id
from app.core.config.repository import JsonConfigRepository
from app.core.device.session import DeviceSession, Frame, Subscription
from app.core.item import ConfigItem
from app.core.model import (
    CoreError,
    Event,
    Interaction,
    Outcome,
    Phase,
    RunMode,
    RunResult,
    Status,
)
from app.core.plan import build_plan
from app.core.runner.events import Events
from app.core.runner.executors import ExecutionPools, finish_before_cancel
from app.core.runner.inputs import RunInputs, read_device, read_inputs
from app.core.runner.maafw import MaaFW
from app.core.runner.run import Run
from app.core.runner.task_flow import TaskFlowRunner

logger = logging.getLogger(__name__)


class Core:
    """Use from a single event loop. The host owns the loop and execution pools."""

    def __init__(
        self,
        config_id: str,
        *,
        workdir: str | Path,
        pools: ExecutionPools,
        repo: JsonConfigRepository | None = None,
        on_event: Callable[[Event], None] | None = None,
        interact: Callable[[Interaction], Awaitable[bool | None]] | None = None,
        confirmation_timeout: float | None = None,
        native: MaaFW | None = None,
        load_inputs: Callable[..., RunInputs] = read_inputs,
    ):
        self.config_id = validate_id(config_id)
        self._root = Path(workdir).resolve()
        self._repo = repo or JsonConfigRepository.at(self._root)
        self._pools = pools
        self._on_event = on_event
        self._interact = interact
        self._timeout = confirmation_timeout
        self._load_inputs = load_inputs
        self._standalone = Events(self.config_id, None, on_event)
        self._device = DeviceSession(native or MaaFW(), self._device_event)
        self._current: Run | None = None
        self._operation: asyncio.Task[RunResult] | None = None
        self._closing: asyncio.Task | None = None
        self._broken = False

    def status(self) -> Status:
        return self._current.status if self._current else Status(self.config_id)

    @property
    def connection_id(self) -> str | None:
        return self._device.connection_id

    def _device_event(self, kind, **data):
        run = self._current
        target = run.events if run and run.accepted else self._standalone
        target.emit(kind, **data)

    async def run(
        self,
        mode: RunMode = RunMode(),
        *,
        images: frozenset[str] = frozenset(),
        on_snapshot: Callable[[str, ConfigItem], None] | None = None,
    ) -> RunResult:
        if self._closing or self._broken or self._current:
            code = "CLOSED" if self._closing or self._broken else "CONFIG_BUSY"
            return RunResult(
                self.config_id, "", mode, Outcome.FAILED, (), False, 0, code
            )
        run = Run(
            self.config_id,
            mode,
            self._root,
            self._repo,
            self._pools,
            self._device,
            self._on_event,
            frozenset(images),
        )
        self._current = run
        self._operation = asyncio.create_task(self._execute(run, on_snapshot))
        return await finish_before_cancel(self._operation, on_cancel=run.request_stop)

    async def _execute(self, run: Run, on_snapshot) -> RunResult:
        leases = ExitStack()
        try:
            try:
                await asyncio.to_thread(
                    leases.enter_context, self._repo.execution(self.config_id)
                )
            except ConfigBusy:
                return run.result("CONFIG_BUSY")
            except OSError:
                return run.result("CONFIG_LOCK_FAILED")
            run.accepted = True
            return await self._accepted(run, on_snapshot, leases)
        finally:
            try:
                await asyncio.to_thread(leases.close)
            finally:
                self._current = None
                self._operation = None

    async def _accepted(self, run: Run, on_snapshot, leases: ExitStack) -> RunResult:
        code, detail = "", ""
        try:
            run.transition(Phase.STARTING)
            run.cancel.check()
            inputs = await asyncio.to_thread(
                self._load_inputs,
                self._repo,
                self._root,
                self.config_id,
                run.mode,
                leases=leases,
            )
            run.cancel.check()
            # Auto preview attaches to the running device without calling _device_spec.
            self.set_preview_fps(inputs.settings.preview_fps)
            run.events.secrets = await asyncio.to_thread(inputs.secrets)
            await run.confirm(inputs, self._interact, self._timeout)
            run.cancel.check()
            plan = await asyncio.to_thread(
                build_plan,
                inputs.config,
                inputs.interface,
                run.mode,
                bundle=inputs.bundle,
                for_execution=True,
            )
            run.cancel.check()
            if inputs.check_plan:
                await asyncio.to_thread(inputs.check_plan, plan)
                run.cancel.check()
            if on_snapshot:
                try:
                    on_snapshot(run.id, inputs.public_config())
                except Exception as exc:
                    logger.warning("Snapshot consumer failed (%s)", type(exc).__name__)
            await run.prepare(inputs)
            await TaskFlowRunner(run, inputs, plan).execute()
        except CoreError as exc:
            code = exc.code
            detail = str(exc) if str(exc) != code else ""
            if code != "CANCELLED":
                run.events.emit("error", code=code, detail=detail, **exc.data)
        except Exception as exc:
            code, detail = "EXECUTION_FAILED", type(exc).__name__
            run.events.emit("error", code=code, detail=detail)
        finally:
            try:
                await run.finish(code, detail)
            finally:
                detail = run.events.scrub_text(detail)
                run.events.secrets = ()
        if run.cleanup_errors:
            self._broken = True
        return run.result(code, detail)

    async def stop(self, run_id: str | None = None) -> RunResult | None:
        run, operation = self._current, self._operation
        if run is None or operation is None or (run_id is not None and run.id != run_id):
            return None
        run.request_stop()
        return await asyncio.shield(operation)

    async def _device_spec(self, leases: ExitStack):
        if self._closing or self._broken:
            raise CoreError("CLOSED")
        settings, spec = await finish_before_cancel(
            asyncio.to_thread(
                read_device, self._repo, self._root, self.config_id, leases
            )
        )
        await asyncio.to_thread(
            self._device.native.configure_process,
            self._root,
            settings.cache_limit_mb,
            settings.save_draw,
        )
        self.set_preview_fps(settings.preview_fps)
        return spec

    async def monitor(self, *, connection_id: str | None = None) -> Subscription:
        """With an explicit connection ID, attach only. Never reopen a stale device."""
        if self._closing or self._broken:
            raise CoreError("CLOSED")
        if connection_id is not None:
            return await self._device.subscribe(None, connection_id=connection_id)
        with ExitStack() as leases:
            return await self._device.subscribe(await self._device_spec(leases))

    def set_preview_fps(self, fps: int):
        self._device.fps = max(1, min(120, int(fps)))

    async def capture(self) -> Frame:
        with ExitStack() as leases:
            spec = None if self.connection_id else await self._device_spec(leases)
            return await self._device.capture(spec)

    async def click(self, connection_id: str, x: int, y: int) -> bool:
        if self._closing or self._current:
            raise CoreError("DEVICE_BUSY")
        return await self._device.click(connection_id, x, y)

    async def _shutdown(self):
        await self.stop()
        await self._device.close()

    async def close(self) -> None:
        if self._closing is None:
            self._closing = asyncio.create_task(self._shutdown())
        await finish_before_cancel(self._closing)
