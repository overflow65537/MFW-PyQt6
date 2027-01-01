"""State owned by one accepted run. Only the host loop changes its public status."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import logging
from pathlib import Path
import time
from uuid import uuid4

from app.core.config.repository import JsonConfigRepository
from app.core.device.session import DeviceSession
from app.core.model import (
    CoreError,
    Interaction,
    Outcome,
    Phase,
    RunMode,
    RunResult,
    Status,
    TaskResult,
)
from app.core.runner.events import Events, NativeCallbacks
from app.core.runner.executors import Cancellation, ExecutionPools
from app.core.runner.inputs import RunInputs
from app.core.service.telemetry_service import TelemetryService
from app.core.utils.resource_run_confirm import (
    acknowledge_resource_run,
    build_resource_run_identity,
    is_resource_run_acknowledged,
)

logger = logging.getLogger(__name__)


class Run:
    def __init__(
        self,
        config_id: str,
        mode: RunMode,
        root: Path,
        repo: JsonConfigRepository,
        pools: ExecutionPools,
        device: DeviceSession,
        on_event,
        images: frozenset[str],
    ):
        self.id = uuid4().hex
        self.config_id = config_id
        self.mode = mode
        self.root = root
        self.repo = repo
        self.pools = pools
        self.device = device
        self.events = Events(config_id, self.id, on_event)
        self.images = images
        self.status = Status(
            config_id, Phase.STARTING, self.id, started_at=time.monotonic()
        )
        self.cancel = Cancellation()
        self.stop_job: asyncio.Future | None = None
        self.callbacks: NativeCallbacks | None = None
        self.telemetry: TelemetryService | None = None
        self.interaction: asyncio.Future | None = None
        self.started = False
        self.tasks: list[TaskResult] = []
        self.target: dict = {}
        self.save_errors: list[str] = []
        self.cleanup_errors: list[str] = []
        self.accepted = False
        self.has_native_run = False

    def transition(self, phase: Phase):
        self.status = replace(self.status, phase=phase)
        self.events.emit("phase", phase=phase)

    def request_stop(self):
        if self.cancel.requested.is_set() or self.status.phase == Phase.FINISHING:
            return
        self.cancel.request()
        if self.interaction is not None:
            self.interaction.cancel()
        if self.accepted:
            self.transition(Phase.STOPPING)
        if self.has_native_run:
            self.stop_job = self.pools.stop(self.device.native)

    async def confirm(self, inputs: RunInputs, interact, timeout: float | None):
        identity = build_resource_run_identity(inputs.interface)
        known = await asyncio.to_thread(
            is_resource_run_acknowledged, identity, self.root
        )
        self.cancel.check()
        if known:
            return
        if interact is None:
            raise CoreError("NEEDS_CONFIRMATION")
        request = Interaction(self.config_id, self.id, uuid4().hex, dict(identity))
        interaction = asyncio.ensure_future(interact(request))
        self.interaction = interaction
        try:
            answer = await asyncio.wait_for(interaction, timeout=timeout)
        except asyncio.CancelledError:
            raise CoreError("CANCELLED") from None
        except TimeoutError as exc:
            raise CoreError("CONFIRMATION_TIMEOUT") from exc
        finally:
            self.interaction = None
        self.cancel.check()
        if answer is None:
            raise CoreError("NEEDS_CONFIRMATION")
        if answer is not True:
            raise CoreError("RESOURCE_REJECTED")
        try:
            await asyncio.to_thread(acknowledge_resource_run, identity, self.root)
        except Exception:
            self.save_failed("CONFIRMATION_SAVE_FAILED")

    async def prepare(self, inputs: RunInputs):
        settings = inputs.settings
        self.telemetry = await asyncio.to_thread(
            TelemetryService,
            inputs.interface,
            enabled=settings.telemetry,
            channel=settings.channel,
        )
        self.cancel.check()
        self.callbacks = NativeCallbacks(
            self.events, self.telemetry, inputs.builtins.i18n_service.translate_text
        )
        native = self.device.native
        native.begin_run(self.cancel.native)
        self.has_native_run = True
        native.callback = self.callbacks.push
        native.roi_enabled = settings.roi_enabled
        native.wechat_ocr = settings.wechat_ocr

    def save_failed(self, code: str):
        self.save_errors.append(code)
        self.events.emit("warning", code=code)

    async def update(self, change, error_code: str):
        try:
            if await asyncio.to_thread(self.repo.update, self.config_id, change):
                self.events.emit("configuration_saved")
        except Exception:
            self.save_failed(error_code)

    async def publish(
        self,
        kind: str,
        *,
        allow_image: bool = True,
        image_key: str | None = None,
        **data,
    ):
        image = None
        if allow_image and (kind in self.images or image_key in self.images):
            image = await self.device.snapshot()
            if not image:
                self.events.emit("warning", code="SCREENSHOT_UNAVAILABLE", event=kind)
        self.events.emit(kind, image=image, **data)

    def result(self, code="", detail="") -> RunResult:
        failed = next(
            (task for task in self.tasks if task.outcome == Outcome.FAILED), None
        )
        cancelled = self.cancel.requested.is_set() or code == "CANCELLED"
        # A completed plan can still inherit a failed task's code below.
        completed_all_tasks = self.started and not code and not cancelled
        if failed or (code and code != "CANCELLED"):
            outcome = Outcome.FAILED
            if failed and code in ("", "CANCELLED"):
                code = failed.code or "TASK_FAILED"
        elif cancelled:
            outcome, code = Outcome.CANCELLED, "CANCELLED"
        elif all(task.outcome == Outcome.SKIPPED for task in self.tasks):
            outcome = Outcome.SKIPPED
        else:
            outcome = Outcome.SUCCEEDED
        assert self.status.started_at is not None
        return RunResult(
            self.config_id,
            self.id,
            self.mode,
            outcome,
            tuple(self.tasks),
            self.started,
            time.monotonic() - self.status.started_at,
            code=code,
            detail=self.events.scrub_text(detail),
            stop_requested=cancelled,
            save_errors=tuple(self.save_errors),
            cleanup_errors=tuple(self.cleanup_errors),
            device=self.target,
            completed_all_tasks=completed_all_tasks,
        )

    async def _finish_telemetry(self, result: RunResult):
        service = self.telemetry
        if service is None:
            return
        try:
            if result.outcome == Outcome.FAILED:
                attachments = []
                if service.is_active and service.want_attachments and self.target:
                    image = await self.device.snapshot()
                    if image:
                        attachments.append(
                            dict(
                                filename="screenshot.png",
                                bytes=image,
                                content_type="image/png",
                            )
                        )
                service.on_run_failed(error=result.code, attachments=attachments)
            elif result.outcome == Outcome.CANCELLED:
                service.on_run_cancelled()
            else:
                service.on_run_finished()
        except Exception:
            self.events.emit("warning", code="TELEMETRY_FAILED")

    async def finish(self, code: str, detail: str):
        self.transition(Phase.FINISHING)
        if self.stop_job is not None:
            try:
                await self.stop_job
            except Exception:
                self.cleanup_errors.append("STOP_REQUEST_FAILED")
        if self.has_native_run:
            try:
                await asyncio.to_thread(self.device.native.wait_stopped)
            except Exception:
                self.cleanup_errors.append("STOP_WAIT_FAILED")
        if self.callbacks:
            self.callbacks.drain()

        result = self.result(code, detail)
        if self.started:
            await self.publish(
                "run_summary",
                outcome=result.outcome,
                code=result.code,
                allow_image=not result.stop_requested,
            )
        await self._finish_telemetry(result)
        if self.has_native_run:
            try:
                await self.device.release_run()
            except Exception:
                self.cleanup_errors.append("RELEASE_FAILED")
            finally:
                self.device.native.callback = None
        if self.callbacks:
            self.callbacks.close()
        if self.telemetry:
            try:
                await asyncio.to_thread(self.telemetry.shutdown)
            except Exception:
                self.events.emit("warning", code="TELEMETRY_FLUSH_FAILED")
