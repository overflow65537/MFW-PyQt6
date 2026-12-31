"""One desktop run's delivery policy, log summary and hourly reminders."""

from __future__ import annotations

import asyncio
import time
from collections import deque

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.core.model import Event, Outcome, Phase, RunResult
from app.core.run_rule.evaluator import RunRuleDecision, format_decision_zh
from app.utils import notice
from app.utils.logger import logger
from app.utils.notice_content import (
    build_custom_message,
    build_log_summary,
    build_simple_message,
)
from app.utils.notice_settings import Timing, enabled_destinations


def tr(text: str) -> str:
    # Preserve the translation context of the previous desktop messages.
    return QCoreApplication.translate("TaskFlowRunner", text)


class RunNotifications:
    """Only live events reach this consumer. Replaying history has no side effects."""

    def __init__(self, config_id, single, log, *, notify=None):
        self.name = config_id
        self.single = single
        self.log = log
        self.notify = notify or (lambda message: log("INFO", message))
        self.history = deque(maxlen=500)
        self.channels = enabled_destinations()
        self.timings = frozenset(event for event in Timing if cfg.get(event.item))
        self.screenshots = cfg.get(cfg.notice_send_screenshot)
        self.summary_image = None
        self.timer: asyncio.TimerHandle | None = None
        self.stopping = False

    @property
    def images(self) -> frozenset[str]:
        if not any(target.channel.images for target in self.channels):
            return frozenset()
        # Builtins have their own image switch, independent of automatic notices.
        requested = {"notification_requested"}
        if self.screenshots:
            for timing, kind in (
                (Timing.WHEN_CONNECT_SUCCESS, "device_ready"),
                (Timing.WHEN_TASK_SUCCESS, "task_succeeded"),
                (Timing.WHEN_TASK_FAILED, "task_failed"),
                (Timing.WHEN_POST_TASK, "run_summary"),
            ):
                if timing in self.timings and not (
                    self.single and kind == "run_summary"
                ):
                    requested.add(kind)
        return frozenset(requested)

    def collect(self, level, text):
        self.history.append(f"[{time.strftime('%H:%M:%S')}][{level}]{text}")

    def _send(self, timing, title, text, image=None):
        if not self.channels or (timing is not None and timing not in self.timings):
            return
        if timing is None:
            builder = build_custom_message
        else:
            title = f"[{self.name}] {title}"
            builder = (
                build_log_summary
                if timing in (Timing.WHEN_POST_TASK, Timing.WHEN_TASK_TIMEOUT)
                else build_simple_message
            )
        try:
            notice.broadcast_enabled_notices(
                self.channels, builder(title, text, image_bytes=image)
            )
        except Exception as exc:  # noqa: BLE001 - delivery must never fail the run
            logger.warning("Failed to queue notification (%s)", type(exc).__name__)
            self.log("WARNING", tr("Failed to send notification"))

    def cancel_timer(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None

    def _remind(self, entry: str, start: float):
        # Measure from the original task start so a suspended PC does not drift.
        elapsed = max(0, int(time.monotonic() - start))
        hours, minutes = elapsed // 3600, elapsed % 3600 // 60
        duration = tr("{} hours {} minutes").format(hours, minutes)
        message = tr(
            "Task entry '{}' has been running for {}. This may indicate a problem. Please check the task status."
        ).format(entry, duration)
        self.log("WARNING", message)
        self._send(
            Timing.WHEN_TASK_TIMEOUT,
            tr("Task running time too long"),
            "\n".join(self.history),
        )
        self.timer = asyncio.get_running_loop().call_later(
            3600 - elapsed % 3600, self._remind, entry, start
        )

    def consume(self, event: Event):
        d = event.data
        if event.kind == "phase" and d["phase"] in (Phase.STOPPING, Phase.FINISHING):
            self.stopping = True
            self.cancel_timer()
        elif event.kind == "run_started":
            self.name = d["name"] or self.name
            self._send(
                Timing.WHEN_FLOW_STARTED,
                tr("Task Flow Started"),
                tr("Task flow has been started."),
            )
        elif event.kind == "device_ready":
            self._send(
                Timing.WHEN_CONNECT_SUCCESS,
                tr("Device Connected Successfully"),
                tr("Device has been connected successfully."),
                event.image,
            )
        elif event.kind == "connection_failed":
            self._send(
                Timing.WHEN_CONNECT_FAILED, tr("Device Connection Failed"), d["code"]
            )
        elif event.kind == "task_started" and not self.single and not self.stopping:
            self.cancel_timer()
            self.timer = asyncio.get_running_loop().call_later(
                3600, self._remind, d.get("entry") or d["name"], d["started_at"]
            )
        elif event.kind == "task_finished":
            self.cancel_timer()
            if d["outcome"] == Outcome.SUCCEEDED:
                self._send(
                    Timing.WHEN_TASK_SUCCESS,
                    tr("Task Completed"),
                    tr("Task '{}' has been completed successfully.").format(d["name"]),
                    event.image,
                )
            elif d["outcome"] == Outcome.FAILED:
                self._send(
                    Timing.WHEN_TASK_FAILED,
                    tr("Task Failed"),
                    tr("Task '{}' failed.").format(d["name"]) + " " + d["code"],
                    event.image,
                )
        elif event.kind == "notification_requested":
            self._send(None, d["title"], d["text"], event.image)
        elif event.kind == "run_summary":
            self.summary_image = event.image
        elif event.kind == "system_notification":
            self.notify(d["text"])
        elif event.kind == "sound_requested":
            if isinstance(QApplication.instance(), QApplication):
                QApplication.beep()
        elif event.kind == "rule":
            message = (
                f"{d['name']} · {format_decision_zh(RunRuleDecision(**d['decision']))}"
            )
            self.log("INFO", message)
            if d.get("system"):
                self.notify(message)
            if d.get("external"):
                self._send(None, tr("Run rule notification"), message)

    def finish(self, result: RunResult):
        self.cancel_timer()
        if result.started and not result.stop_requested and not self.single:
            title = tr("Task Flow Completed") if result.ok else tr("Task Flow Failed")
            self._send(
                Timing.WHEN_POST_TASK,
                title,
                "\n".join(self.history),
                self.summary_image,
            )
        self.summary_image = None
