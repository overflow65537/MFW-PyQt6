"""Execute a previously validated plan. No global selection or application actions."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime
from functools import partial
import time

from app.core.builtin_task_loader import BuiltinTaskContext
from app.core.device.targets import window_owner
from app.core.model import CoreError, Outcome, Phase, TaskResult
from app.core.plan import ExecutionPlan, PreparedTask, SkippedTask
from app.core.run_rule import (
    CODE_DISABLED,
    CODE_INVALID_RULE,
    NOTIFY_WHEN_ALLOWED,
    NOTIFY_WHEN_SKIPPED,
    evaluate_run_rule,
    get_task_run_rule_state,
)
from app.core.runner.inputs import RunInputs, save_device, save_success
from app.core.runner.maafw import TaskRunResult
from app.core.runner.programs import run_pretask, run_program
from app.core.runner.run import Run


class TaskFlowRunner:
    def __init__(self, run: Run, inputs: RunInputs, plan: ExecutionPlan):
        # Run.prepare installs both services before constructing the runner.
        assert run.telemetry is not None and run.callbacks is not None
        self.telemetry = run.telemetry
        self.callbacks = run.callbacks
        self.run = run
        self.inputs = inputs
        self.plan = plan
        self.device = run.device
        self.native = run.device.native
        self.emit = run.events.emit
        self.cancel = run.cancel

    async def execute(self):
        for code in self.plan.warnings:
            self.emit("warning", code=code)
        tasks = self.plan.tasks
        if tasks:
            await self._start(tasks)
        else:
            self.emit("warning", code="NO_TASKS")
        for item in self.plan.steps:
            self.cancel.check()
            await self._execute_one(item)
            self.cancel.check()

    async def _start(self, tasks: tuple[PreparedTask, ...]):
        run = self.run
        spec = self.plan.device
        native_tasks = any(not t.task.is_builtin_task() for t in tasks)
        if native_tasks:
            self.device.validate(spec)
        self.cancel.check()
        run.started = True
        self.emit(
            "run_started",
            count=len(self.plan.steps),
            task_ids=[item.task.item_id for item in self.plan.steps],
            single=bool(run.mode.task_id),
            name=self.inputs.config.name,
            bundle=self.plan.bundle_name,
        )
        self.telemetry.on_run_start([item.task.name for item in tasks], spec.controller)
        for entry in self.plan.pretasks:
            self.cancel.check()
            await run_pretask(
                entry,
                spec.bundle,
                self.inputs.interface.get("option", {}),
                self.cancel.native,
                self.emit,
            )
        if native_tasks:
            await self._start_device()
        self.cancel.check()
        run.transition(Phase.RUNNING)

    async def _load(self):
        spec = self.plan.device
        settings = self.inputs.settings
        await asyncio.to_thread(
            self.native.configure_process,
            self.run.root,
            settings.cache_limit_mb,
            settings.save_draw,
        )
        gpu = spec.settings.get("gpu", -1) if settings.enable_gpu else -2
        paths = spec.resource.get("path")
        if not paths:
            raise CoreError("RESOURCE_PATH_EMPTY")
        extra = spec.controller.get("attach_resource_path") or []
        for primary, group in ((True, paths), (False, extra)):
            if isinstance(group, str):
                group = [group]
            for raw in group:
                self.cancel.check()
                name = str(raw).replace("{PROJECT_DIR}", "").strip().lstrip("\\/")
                path = (spec.bundle / name).resolve()
                if not await asyncio.to_thread(path.is_dir):
                    if not primary:
                        continue
                    raise CoreError("RESOURCE_MISSING", str(path))
                self.emit("resource_loading", path=str(path))
                if not await asyncio.to_thread(self.native.load_resource, path, gpu):
                    raise CoreError("RESOURCE_LOAD_FAILED", str(path))
            expected = spec.resource.get("hash")
            if primary and expected:
                actual = await asyncio.to_thread(self.native.resource_hash)
                if actual != str(expected).strip():
                    self.emit("warning", code="RESOURCE_HASH_MISMATCH")

    async def _start_device(self, *, reconnect=False):
        spec = self.plan.device
        self.cancel.check()
        if not reconnect:
            await self._load()
        self.cancel.check()
        try:
            if reconnect:
                connector = await self.device.reconnect(spec, self.cancel.requested)
                await self._load()
            else:
                connector = await self.device.acquire_run(spec, self.cancel.requested)
            self.run.events.connection_id = self.device.connection_id
            self.cancel.check()
            start = time.monotonic()
            await self.device.capture()
            self.emit(
                "native",
                payload={"name": "speed_test", "details": time.monotonic() - start},
            )
        except CoreError as exc:
            if exc.code != "CANCELLED":
                self.emit("connection_failed", code=exc.code)
            raise
        except Exception as exc:
            self.emit("connection_failed", code="SCREENSHOT_FAILED")
            raise CoreError("SCREENSHOT_FAILED") from exc
        self.cancel.check()
        detected = connector.detected
        values = {**connector.options, **detected}
        target = {
            key: values[key]
            for key in (
                "hwnd",
                "window_id",
                "address",
                "device_name",
                "adb_path",
                "window_name",
                "class_name",
            )
            if key in values
        }
        if connector.kind == "adb":
            extras = values.get("config", {}).get("extras", {})
            target["extras"] = {
                name: {
                    k: item[k] for k in ("pid", "index", "enable", "path") if k in item
                }
                for name, item in extras.items()
                if name in ("ld", "mumu") and isinstance(item, dict)
            }
        if connector.kind == "win32" and connector.target:
            target["owner_pid"] = window_owner(target.get("hwnd"))
        target.update(platform=connector.kind, identity=connector.target)
        self.run.target = target
        if detected:
            await self.run.update(
                partial(
                    save_device,
                    bundle=self.plan.bundle_name,
                    spec=spec,
                    detected=detected,
                ),
                "DEVICE_SAVE_FAILED",
            )
        self.cancel.check()
        await asyncio.to_thread(
            self.native.start_agents,
            self.plan.agents,
            spec,
            str(self.inputs.interface.get("version", "")),
            self.inputs.settings.language,
        )
        self.cancel.check()
        await self.run.publish(
            "device_ready",
            connection_id=self.device.connection_id,
            controller=connector.name,
            platform=connector.kind,
        )

    def _skip(self, item: PreparedTask) -> bool:
        if self.run.mode.task_id or item.task.is_builtin_task():
            return False
        decision = evaluate_run_rule(item.rule, get_task_run_rule_state(item.task))
        if decision.code == CODE_DISABLED:
            return False
        notify = item.rule.get("notify") or {}
        actual = NOTIFY_WHEN_ALLOWED if decision.allow else NOTIFY_WHEN_SKIPPED
        match = notify.get("when", NOTIFY_WHEN_SKIPPED) == actual
        if decision.code == CODE_INVALID_RULE:
            self.emit("warning", code="INVALID_CRON")
        self.emit(
            "rule",
            name=item.task.name,
            decision=asdict(decision),
            system=bool(match and notify.get("system")),
            external=bool(match and notify.get("external")),
        )
        return not decision.allow

    async def _execute_one(self, item: PreparedTask | SkippedTask):
        run, task = self.run, item.task
        start = time.monotonic()
        run.status = replace(run.status, task_id=task.item_id, task_started_at=start)
        run.events.task_id = task.item_id
        fatal = None
        native = None
        code = ""
        try:
            if isinstance(item, SkippedTask):
                outcome, code = Outcome.SKIPPED, item.code
            elif self._skip(item):
                outcome = Outcome.SKIPPED
                code = "RULE_SKIPPED"
            else:
                self.cancel.check()
                self.emit(
                    "task_started", name=task.name, entry=item.entry, started_at=start
                )
                if task.is_builtin_task():
                    successful = await self._builtin(item)
                    outcome = Outcome.SUCCEEDED if successful else Outcome.FAILED
                    if not successful:
                        code = "BUILTIN_FAILED"
                else:
                    native = await self._native(item)
                    outcome = Outcome(native.value)
                    if self.native.aborted:
                        outcome, code = Outcome.FAILED, "ABORT"
                    elif outcome == Outcome.FAILED:
                        code = "TASK_FAILED"
        except CoreError as exc:
            fatal = exc
            outcome, code = Outcome.FAILED, exc.code
        except Exception as exc:
            fatal = CoreError("EXECUTION_FAILED", type(exc).__name__)
            outcome, code = Outcome.FAILED, fatal.code

        # This is the only settlement point. Later stops cannot roll back a success.
        if (
            self.cancel.requested.is_set()
            or outcome == Outcome.CANCELLED
            or code == "CANCELLED"
        ):
            outcome, code = Outcome.CANCELLED, "CANCELLED"
            fatal = CoreError("CANCELLED")
        result = TaskResult(
            task.item_id,
            task.name,
            outcome,
            code,
            time.monotonic() - start,
            native.value if native is not None else None,
        )
        run.tasks.append(result)
        run.status = replace(run.status, task_id=None, task_started_at=None)
        if (
            outcome == Outcome.SUCCEEDED
            and isinstance(item, PreparedTask)
            and not run.mode.task_id
            and item.rule.get("enabled")
        ):
            await run.update(
                partial(
                    save_success,
                    bundle=self.plan.bundle_name,
                    prepared=item,
                    when=datetime.now(),
                ),
                "RULE_SAVE_FAILED",
            )
        await run.publish(
            "task_finished",
            name=task.name,
            outcome=outcome,
            code=code,
            elapsed=result.elapsed,
            allow_image=outcome in (Outcome.SUCCEEDED, Outcome.FAILED),
            image_key=f"task_{outcome.value}",
        )
        run.events.task_id = None
        if fatal:
            raise fatal

    async def _native(self, item: PreparedTask) -> TaskRunResult:
        async def submit():
            self.cancel.check()
            self.telemetry.prepare_task(item.entry, item.options, item.task.name)
            try:
                return await self.run.pools.submit(
                    self.native,
                    item.entry,
                    deepcopy(item.override),
                    self.cancel.requested,
                )
            finally:
                self.callbacks.drain()

        result = await submit()
        if (
            result is not TaskRunResult.FAILED
            or self.native.aborted
            or self.cancel.requested.is_set()
        ):
            return result
        if not await asyncio.to_thread(self.native.has_cached_image_error):
            return result
        self.cancel.check()
        self.emit("warning", code="CACHED_IMAGE_RECONNECT")
        await self._start_device(reconnect=True)
        return await submit()

    async def _builtin(self, item: PreparedTask) -> bool:
        async def external(title, text, include_screenshot):
            await self.run.publish(
                "notification_requested",
                title=title,
                text=text,
                include_screenshot=include_screenshot,
                allow_image=include_screenshot,
            )

        async def sound():
            self.emit("sound_requested")

        context = BuiltinTaskContext(
            log=lambda level, text: self.emit("log", level=level, text=text),
            sleep=self.cancel.sleep,
            is_stopping=self.cancel.requested.is_set,
            notify_system=lambda text: self.emit("system_notification", text=text),
            notify_external=external,
            capture_screenshot=self.device.snapshot,
            start_process=partial(run_program, self.run.root, self.cancel.native),
            play_system_sound=sound,
            tr=self.inputs.builtins.i18n_service.translate_text,
        )
        try:
            result = await self.inputs.builtins.execute(
                item.task.builtin_key, context, deepcopy(item.options)
            )
        except CoreError:
            raise
        except Exception as exc:
            self.emit("warning", code="BUILTIN_FAILED", reason=type(exc).__name__)
            return False
        if result.message:
            self.emit(
                "log", level="INFO" if result.success else "ERROR", text=result.message
            )
        return result.success
