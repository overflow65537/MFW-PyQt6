"""Per-configuration runtime state and runner lifecycle."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
import time
from typing import Any, Callable, TYPE_CHECKING

from PySide6.QtCore import QByteArray, QObject, Signal, Slot

from app.common.constants import POST_ACTION
from app.common.signal_bus import signalBus
from app.core.core import Core
from app.core.model import CoreError, Event, Outcome, Phase, RunMode, RunResult
from app.desktop.contracts import RuntimeState, StartResult
from app.desktop.holiday import emit_holiday_startup_logs
from app.desktop.log_processor import CallbackLogProcessor
from app.desktop.notifications import RunNotifications, tr
from app.desktop.post_actions import PostActionHandler
from app.desktop.preflight import DesktopInputs
from app.desktop.signals import RuntimeSignals
from app.utils.logger import logger

if TYPE_CHECKING:
    from app.desktop.instances import InstanceManager


@dataclass(slots=True)
class RuntimeLogEntry:
    """UI-independent log record retained by one configuration context."""

    level: str
    text: str
    timestamp: str
    task_id: str | None = None
    image_bytes: QByteArray | None = None


class RuntimeLogStore(QObject):
    """Bounded in-memory log history owned by one runtime context."""

    entry_added = Signal(object)
    cleared = Signal()

    def __init__(
        self,
        *,
        max_entries: int = 500,
        task_id_provider: Callable[[], str | None] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._max_entries = max(1, int(max_entries))
        self._task_id_provider = task_id_provider
        self._entries: list[RuntimeLogEntry] = []

    @property
    def entries(self) -> tuple[RuntimeLogEntry, ...]:
        return tuple(self._entries)

    def set_max_entries(self, value: int) -> None:
        self._max_entries = max(1, int(value))
        if len(self._entries) > self._max_entries:
            del self._entries[: len(self._entries) - self._max_entries]

    @Slot(str, str)
    def append(self, level: str, text: str) -> None:
        task_id = self._task_id_provider() if self._task_id_provider else None
        entry = RuntimeLogEntry(
            level=str(level or "INFO").upper(),
            text=str(text or ""),
            timestamp=datetime.now().strftime("%H:%M:%S"),
            task_id=task_id,
        )
        self._entries.append(entry)
        if len(self._entries) > self._max_entries:
            del self._entries[: len(self._entries) - self._max_entries]
        self.entry_added.emit(entry)

    @Slot()
    def clear(self) -> None:
        self._entries.clear()
        self.cleared.emit()


class RuntimeMonitorState(QObject):
    """Latest monitor frame/ROI state for one configuration context."""

    frame_changed = Signal(object)
    frame_cleared = Signal()
    roi_changed = Signal(object)
    ready_changed = Signal(bool)
    ready = False

    def set_ready(self, ready: bool):
        if self.ready != ready:
            self.ready = ready
            self.ready_changed.emit(ready)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._latest_frame: Any | None = None
        self._latest_roi: dict | None = None

    @property
    def latest_frame(self) -> Any | None:
        frame = self._latest_frame
        copy = getattr(frame, "copy", None)
        return copy() if callable(copy) else frame

    @property
    def latest_roi(self) -> dict | None:
        return deepcopy(self._latest_roi)

    @Slot(object)
    def update_frame(self, frame: Any) -> None:
        copy = getattr(frame, "copy", None)
        self._latest_frame = copy() if callable(copy) else frame
        self.frame_changed.emit(self.latest_frame)

    @Slot()
    def clear_frame(self) -> None:
        self._latest_frame = None
        self.frame_cleared.emit()

    @Slot(dict)
    def update_roi(self, payload: dict) -> None:
        if not isinstance(payload, dict):
            return
        if payload.get("clear"):
            self._latest_roi = None
        else:
            self._latest_roi = deepcopy(payload)
        self.roi_changed.emit(self.latest_roi or {"clear": True})

    @Slot()
    def clear_roi(self) -> None:
        self._latest_roi = None
        self.roi_changed.emit({"clear": True})

    @Slot()
    def clear(self) -> None:
        self.clear_frame()
        self.clear_roi()


class RuntimeContext(QObject):
    """Present one Core. The desktop never infers lifecycle from button text."""

    state_changed = Signal(str)

    def __init__(self, config_id: str, manager: InstanceManager):
        super().__init__()
        self.config_id = config_id
        self.manager = manager
        self.events = RuntimeSignals(self)
        self.inputs = DesktopInputs()
        self.core = Core(
            config_id,
            workdir=manager.root,
            pools=manager.pools,
            repo=manager.repo,
            load_inputs=self.inputs,
            on_event=self.receive,
            interact=manager.confirm,
        )
        self.logs = RuntimeLogStore(
            task_id_provider=lambda: self.current_task, parent=self
        )
        self.monitor = RuntimeMonitorState(parent=self)
        self.log_processor = CallbackLogProcessor(self.events, parent=self)
        self.events.log_output.connect(self.logs.append)
        self.events.log_clear_requested.connect(self.logs.clear)
        self.events.monitor_recognition_roi.connect(self.monitor.update_roi)
        self.state = RuntimeState.IDLE
        self.retired = False
        self.reusable = True
        self.closed = False
        self.run_task: asyncio.Task | None = None
        self._accepted: asyncio.Future | None = None
        self._stopping = asyncio.Event()
        self._stop_task: asyncio.Task | None = None
        self._subscriptions = {}
        self._releasing = {}
        self._connecting = 0
        self.device_ready = False
        self.current_task: str | None = None
        self.statuses = {}
        self.last_result: RunResult | None = None
        self._notifications: RunNotifications | None = None
        self._run_id = None
        self._post = None
        self._begin = self._elapsed = 0.0
        self._holiday = None
        self._manual = False
        self._clear = False
        self._saved = False

    @property
    def monitoring(self):
        return bool(
            self._connecting or self._releasing or any(not sub.closed for sub in self._subscriptions)
        )

    async def subscribe(self, *, auto: bool):
        if not self.reusable:
            raise CoreError("RESTART_REQUIRED")
        if self.retired or self.manager.closing or self.manager.migrating:
            raise CoreError("CLOSED")
        connection_id = self.core.connection_id
        if auto and not (self.device_ready and connection_id):
            raise CoreError("STALE_CONNECTION")
        self._connecting += 1
        try:
            subscription = await self.core.monitor(
                connection_id=connection_id if auto else None
            )
            if self.retired or self.manager.closing or (auto and (
                not self.device_ready or connection_id != self.core.connection_id
            )):
                await subscription.close()
                raise CoreError("STALE_CONNECTION")
            self._subscriptions[subscription] = auto
            return subscription
        finally:
            self._connecting -= 1

    async def unsubscribe(self, subscription):
        # Task teardown and the display can notice the end at the same time.
        if subscription not in self._subscriptions:
            return
        if subscription not in self._releasing:
            self._releasing[subscription] = asyncio.create_task(
                self._release_subscription(subscription)
            )
        await asyncio.shield(self._releasing[subscription])

    async def _release_subscription(self, subscription):
        try:
            await subscription.close()
        finally:
            self._subscriptions.pop(subscription, None)
            self._releasing.pop(subscription, None)

    @property
    def is_running(self):
        return self.run_task is not None

    def _state(self, state):
        if state != self.state:
            self.state = state
            self.state_changed.emit(state.value)

    def _status(self, task_id, value):
        if value:
            self.statuses[task_id] = value
        else:
            self.statuses.pop(task_id, None)
        self.events.task_status_changed.emit(task_id, value)

    def _log(self, level, text):
        self.events.log_output.emit(level, text)

    def _warning(self, message):
        self._log("WARNING", message)
        signalBus.info_bar_requested.emit("warning", f"[{self.config_id}] {message}")

    def _snapshot(self, run_id, config):
        if self._run_id == run_id:
            self._post = next(
                (
                    t.task_option.get("post_action")
                    for t in config.tasks
                    if t.item_id == POST_ACTION
                ),
                None,
            )

    def _phase(self, event):
        phase = event.data["phase"]
        if phase == Phase.STARTING:
            self._run_id = event.run_id
            if self._clear:
                self.events.log_clear_requested.emit()
            if not self._accepted.done():
                self._accepted.set_result(StartResult(self.config_id, True))
            self._holiday = asyncio.create_task(
                emit_holiday_startup_logs(self._log, self.events.set_window_title.emit)
            )
        if phase in (Phase.STOPPING, Phase.FINISHING):
            self.device_ready = False
            self.monitor.set_ready(False)
            if phase == Phase.FINISHING and self._begin:
                self._elapsed = time.monotonic() - self._begin
        self._state(RuntimeState(phase.value))

    def receive(self, event: Event):
        if self.retired or event.config_id != self.config_id:
            return
        if event.run_id and event.run_id != self.core.status().run_id:
            return
        data = event.data
        if event.kind == "phase":
            self._phase(event)
        elif event.kind == "run_started":
            self._begin = time.monotonic()
            self.manager.awake(self.config_id, True)
            self._log("INFO", f"{data['name']} · {tr('Task Flow Started')}")
            if not data["single"]:
                for task_id in data["task_ids"]:
                    self._status(task_id, "waiting")
        elif event.kind == "task_started":
            self.current_task = event.task_id
            self._status(event.task_id, "running")
        elif event.kind == "task_finished":
            outcome = data["outcome"]
            self._status(
                event.task_id,
                "completed" if outcome == Outcome.SUCCEEDED else outcome.value,
            )
            level = "ERROR" if outcome == Outcome.FAILED else "INFO"
            text = {
                Outcome.FAILED: tr("Task Failed"),
                Outcome.CANCELLED: tr("Task cancelled"),
                Outcome.SKIPPED: tr("Skipped by run rule"),
                Outcome.SUCCEEDED: tr("Task Completed"),
            }[outcome]
            self._log(level, f"{data['name']} · {text}")
            self.current_task = None
        elif event.kind == "native":
            payload = data["payload"]
            if (
                payload.get("name") != "recognition_roi"
                or payload.get("connection_id") == self.core.connection_id
            ):
                self.events.callback.emit(payload)
        elif event.kind == "agent_log":
            self._log("INFO", f"[Agent {data['index']}] {data['text']}")
        elif event.kind == "log":
            self._log(data["level"], data["text"])
        elif event.kind == "configuration_saved":
            self._saved = True
        elif event.kind == "device_ready":
            self.device_ready = True
            self.monitor.set_ready(True)
            self._log("INFO", tr("Device connected successfully"))
        elif event.kind == "device_disconnected":
            self.device_ready = False
            self.monitor.set_ready(False)
            self.monitor.clear()
        elif event.kind == "device_connecting":
            self._log("INFO", f"{tr('Connecting to device')} · {data['controller']}")
        elif event.kind == "device_waiting":
            self._log("INFO", tr("Waiting for device · {}s").format(data["seconds"]))
        elif event.kind == "device_setup":
            self.events.controller_setup_hint_requested.emit(
                {
                    **self.inputs.hint,
                    "reason": data.get("reason", ""),
                    "controller_name": data.get("controller", ""),
                }
            )
        elif event.kind in ("error", "warning"):
            self._diagnostic(event)
        if self._notifications and event.run_id:
            self._notifications.consume(event)

    def _diagnostic(self, event):
        data = event.data
        code = data["code"]
        if code == "SELECTION_RESET":
            self.events.controller_setup_hint_requested.emit(
                {
                    **self.inputs.hint,
                    "reason": "controller_not_found",
                }
            )
        messages = {
            "SELECTION_RESET": tr(
                "Controller or resource in current config does not exist in interface. They have been reset to default. Please check and run again."
            ),
            "RESOURCE_REJECTED": tr("Resource run cancelled"),
            "CONFIG_BUSY": tr("Configuration is already in use"),
            "BUNDLE_BUSY": tr("Resource update in progress. Try again when it finishes."),
            "DEVICE_BUSY": tr("Device is in use by another task or preview"),
            "RESOURCE_HASH_MISMATCH": tr(
                "Resource hash differs from the declared value"
            ),
            "NO_TASKS": tr("No tasks to run"),
            "SCREENSHOT_UNAVAILABLE": tr(
                "No screenshot available for this notification"
            ),
            "ADMIN_REQUIRED": tr("This controller requires administrator privileges"),
            "AGENT_EXITED": tr("Agent stopped unexpectedly"),
            "AGENT_ENTRY_MISSING": tr("Agent entry script is missing"),
            "AGENT_IDENTIFIER_BUSY": tr("Agent identifier is already in use"),
            "AGENT_CONNECTION_FAILED": tr("Failed to connect to the Agent"),
            "CACHED_IMAGE_RECONNECT": tr("Reconnecting after a cached image error"),
            "INCOMPATIBLE_DEVICE": tr(
                "Device settings changed. Close the preview and reconnect."
            ),
            "RULE_SAVE_FAILED": tr("Cannot save the task's run history"),
            "DEVICE_SAVE_FAILED": tr("Could not save the detected device settings"),
            "DEVICE_CONNECTION_FAILED": tr("Device connection failed"),
            "SCREENSHOT_FAILED": tr("Failed to capture a screenshot"),
            "START_TASK_NOT_FOUND": tr(
                "The requested starting task is missing. Starting from the first task."
            ),
            "ABORT": tr("Execution aborted"),
            "PIPELINE_CHECK_FAILED": tr(
                "Pipeline check failed, resource loading aborted."
            ),
        }
        text = messages.get(code, code)
        detail = data.get("detail", "")
        if detail and detail != code:
            text += f" · {detail}"
        self._log("INFO" if code == "RESOURCE_REJECTED" else event.kind.upper(), text)
        if event.kind == "error" and code not in ("RESOURCE_REJECTED", "DEVICE_SETUP"):
            signalBus.info_bar_requested.emit("error", f"[{self.config_id}] {text}")

    async def start(self, task_id=None, *, start_task_id=None, clear_logs=False):
        """Reserve this slot immediately. Report acceptance after the OS lock."""
        if self.is_running or self.retired or self.manager.closing or not self.reusable:
            return StartResult(self.config_id, False, "unavailable")
        mode = RunMode(task_id=task_id, start_from=start_task_id)
        self._clear = clear_logs
        self._saved = self._manual = self.device_ready = False
        self._post = self._holiday = self._stop_task = self._run_id = None
        self._begin = self._elapsed = 0.0
        self._stopping = asyncio.Event()
        accepted = self._accepted = asyncio.get_running_loop().create_future()
        self.run_task = asyncio.create_task(
            self._drive(mode), name=f"desktop-{self.config_id}"
        )
        self._state(RuntimeState.STARTING)
        return await asyncio.shield(accepted)

    async def _drive(self, mode):
        failed = False
        follow_up = None
        try:
            if self._stopping.is_set():
                return
            notices = RunNotifications(self.config_id, bool(mode.task_id), self._log)
            self._notifications = notices
            self.events.log_output.connect(notices.collect)
            result = await self.core.run(
                mode, images=notices.images, on_snapshot=self._snapshot
            )
            self.last_result = result
            if result.cleanup_errors:
                # A poisoned Core permanently rejects both runs and new previews.
                self.reusable = False
            failed = not result.ok and result.outcome != Outcome.CANCELLED
            if not self._run_id:
                message = (
                    tr("Configuration is already in use")
                    if result.code == "CONFIG_BUSY"
                    else result.code
                )
                self._warning(message)
                if not self._accepted.done():
                    self._accepted.set_result(
                        StartResult(self.config_id, False, result.code, notified=True)
                    )
                return
            self.current_task = None
            self.monitor.clear_roi()
            for subscription, auto in tuple(self._subscriptions.items()):
                if auto:
                    await self.unsubscribe(subscription)
            self.manager.awake(self.config_id, False)
            if result.cleanup_errors:
                self._warning(tr("Cleanup failed. Restart the application to use this configuration again."))
            if result.started:
                title = {
                    Outcome.SUCCEEDED: tr("Task Flow Completed"),
                    Outcome.CANCELLED: tr("Task flow cancelled"),
                    Outcome.SKIPPED: tr("All tasks skipped"),
                    Outcome.FAILED: tr("Task Flow Failed"),
                }[result.outcome]
                self._log("ERROR" if failed else "INFO", title)
            notices.finish(result)
            self.events.task_flow_finished.emit(
                {
                    "config_id": self.config_id,
                    "run_id": result.run_id,
                    "manual_stop": self._manual,
                    "need_stop": result.stop_requested,
                    "single_task_mode": bool(mode.task_id),
                    "tasks_started": bool(result.tasks),
                    "outcome": result.outcome.value,
                }
            )
            if self.inputs.changed or self._saved:
                try:
                    self.manager.refresh(self.config_id)
                except Exception:
                    logger.exception(
                        "Failed to refresh editor after running %s", self.config_id
                    )
            if isinstance(self._post, dict) and not self._manual:
                handler = PostActionHandler(self.manager, self._log, self._stopping)
                try:
                    follow_up = await handler.run(self._post, result, self._elapsed)
                except Exception as exc:
                    self._warning(
                        f"{tr('Post-run action failed')} · {type(exc).__name__}"
                    )
        except Exception as exc:
            failed = True
            logger.exception("Desktop run failed for %s", self.config_id)
            self._log("ERROR", f"{self.config_id} · {type(exc).__name__}")
        finally:
            if not self._accepted.done():
                self._accepted.set_result(
                    StartResult(self.config_id, False, "failed" if failed else "cancelled",
                                notified=not failed)
                )
            if self._holiday:
                self._holiday.cancel()
                await asyncio.gather(self._holiday, return_exceptions=True)
            if self._notifications:
                self._notifications.cancel_timer()
                self.events.log_output.disconnect(self._notifications.collect)
                self._notifications = None
            for tid in tuple(self.statuses):
                self._status(tid, "")
            self.manager.awake(self.config_id, False)
            self._post = None
            self.run_task = None
            self._state(RuntimeState.FAILED if failed else RuntimeState.IDLE)
        if follow_up and not self._stopping.is_set() and not self.manager.closing:
            if not await self.manager.start(
                follow_up, clear_logs=True, activate_ui=True
            ):
                self._warning(
                    f"{tr('Next configuration is missing or busy')} · {follow_up}"
                )

    async def stop(self, *, manual=True):
        if not self.is_running:
            return True
        self._manual |= manual
        self._stopping.set()
        if self._stop_task is None:
            run_id = self.core.status().run_id
            if run_id:
                self._stop_task = asyncio.create_task(self.core.stop(run_id))
            self._state(RuntimeState.STOPPING)
        return True

    async def close(self):
        if self.closed:
            return
        await self.stop(manual=False)
        task = self.run_task
        await self.core.close()
        if task:
            await asyncio.shield(task)
        if self._stop_task:
            await self._stop_task
        if self._releasing:
            await asyncio.gather(*tuple(self._releasing.values()))
        self._subscriptions.clear()
        self.closed = self.retired = True
