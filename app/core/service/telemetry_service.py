"""PI v2.9 telemetry 与 focus.trace 处理服务。"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from hashlib import sha256
import importlib
import os
import platform
import sys
import threading
import time
from typing import Any, Mapping
import uuid

from functools import wraps
from app.common.__version__ import __version__
from app.core.utils.telemetry_attachments import (
    parse_unit_interval,
    should_sample_attachments,
)
import logging
from app.utils.version_policy import version_disallows_auto_update

logger = logging.getLogger(__name__)


MAX_OPTION_ITEMS = 100
MAX_OPTION_VALUE_LENGTH = 512
MAX_TRACED_NODES_PER_TASK = 1000


def resolve_trace(details: Mapping[str, Any], message: str) -> bool:
    """解析 PI v2.9.1 focus.trace 的有效值。"""
    if message == "Node.Transition":
        # 流转事件只更新已有 task span，不创建节点 span
        return False
    focus = details.get("focus")
    entry = focus.get(message) if isinstance(focus, Mapping) else None
    if isinstance(entry, Mapping) and isinstance(entry.get("trace"), bool):
        return bool(entry["trace"])
    if message.endswith(".Cancelled"):
        # MaaFw 6.0 取消事件默认不建 span，需显式 trace 才处理
        return False
    return message == "Node.PipelineNode.Failed"


def should_process_node(message: str, details: Mapping[str, Any]) -> bool:
    """过滤无需参与遥测的高频 Node 回调。"""
    if message in ("Node.PipelineNode.Starting", "Node.PipelineNode.Failed"):
        return True
    if message == "Node.Transition":
        # 只更新已有 task span 的最近流转字段，不新建 span，也不依赖 focus
        return True
    if not message.startswith("Node."):
        return False
    focus = details.get("focus")
    entry = focus.get(message) if isinstance(focus, Mapping) else None
    if message.endswith(".Cancelled"):
        # Cancelled 仅当 focus 显式声明 trace=True 时处理
        return isinstance(entry, Mapping) and entry.get("trace") is True
    return isinstance(entry, Mapping) and "trace" in entry


def _unwrap_option_value(value: Any) -> Any:
    if isinstance(value, Mapping) and "value" in value:
        return value.get("value")
    return value


def _bounded_value(value: Any) -> str:
    text = str(value)
    if len(text) > MAX_OPTION_VALUE_LENGTH:
        return text[:MAX_OPTION_VALUE_LENGTH]
    return text


def build_task_option_summary(
    option_values: Mapping[str, Any],
    option_definitions: Mapping[str, Any],
) -> dict[str, str]:
    """生成隐私安全的任务选项摘要。"""
    summary: dict[str, str] = {}
    for option_name, stored_value in option_values.items():
        if len(summary) >= MAX_OPTION_ITEMS or str(option_name).startswith("_"):
            continue
        if option_name not in option_definitions:
            continue
        option_def = option_definitions.get(option_name, {})
        if not isinstance(option_def, Mapping):
            option_def = {}
        option_type = str(option_def.get("type", "select")).lower()
        value = _unwrap_option_value(stored_value)

        if option_type in ("select", "switch"):
            summary[str(option_name)] = _bounded_value(value)
        elif option_type == "checkbox":
            if isinstance(value, list):
                summary[str(option_name)] = _bounded_value(",".join(map(str, value)))
        elif option_type == "hotkey":
            if isinstance(value, Mapping):
                for field_name, field_value in value.items():
                    if len(summary) >= MAX_OPTION_ITEMS:
                        break
                    summary[f"{option_name}.{field_name}"] = _bounded_value(field_value)
        elif option_type == "input" and isinstance(value, Mapping):
            from app.core.utils.option_secret import password_field_names

            secret_fields = password_field_names(option_def)
            input_types = {
                str(item.get("name")): str(item.get("pipeline_type", "string")).lower()
                for item in option_def.get("inputs", [])
                if isinstance(item, Mapping) and item.get("name")
            }
            for field_name, field_value in value.items():
                if len(summary) >= MAX_OPTION_ITEMS:
                    break
                if str(field_name) in secret_fields:
                    continue
                key = f"{option_name}.{field_name}"
                if input_types.get(str(field_name)) in ("int", "bool"):
                    summary[key] = _bounded_value(field_value)
                else:
                    summary[key] = "filled" if str(field_value or "") else "empty"
    return summary


@dataclass(slots=True)
class _TraceState:
    """State for exactly one run and one resource."""

    interface: dict[str, Any] = field(default_factory=dict)
    transaction: Any = None
    task_spans: dict[int, Any] = field(default_factory=dict)
    pending_tasks: dict[str, deque[dict[str, Any]]] = field(
        default_factory=lambda: defaultdict(deque)
    )
    active_task_id: int | None = None
    step_starts: dict[int, tuple[int | None, float]] = field(default_factory=dict)
    traced_nodes: dict[int, int] = field(default_factory=lambda: defaultdict(int))


def _scoped(function):
    """Bind our client only for this synchronous operation, on any host thread."""

    @wraps(function)
    def invoke(self, *args, **kwargs):
        if not self._active:
            return
        try:
            with self._sentry.new_scope() as scope:
                scope.set_client(self._client)
                scope.set_user({"id": self._user})
                for key, value in self._tags.items():
                    scope.set_tag(key, value)
                return function(self, *args, **kwargs)
        except Exception as exc:
            logger.warning(
                "Telemetry %s failed (%s)", function.__name__, type(exc).__name__
            )

    return invoke


class TelemetryService:
    """One optional Sentry client per run. Never reconfigure the process-wide SDK."""

    def __init__(
        self,
        interface: Mapping[str, Any],
        *,
        enabled: bool = True,
        channel: int = 2,
        debug_override: bool | None = None,
    ):
        self._interface = dict(interface)
        self._state = _TraceState(interface=self._interface)
        self._active = False
        self._tracing = False
        self._client = None
        self._sentry = None
        self._lock = threading.RLock()
        self._failure_attachments_sample_rate = 0.0
        self.want_attachments = False
        try:
            if enabled and not self.is_forced_disabled(interface, debug_override):
                self._configure(channel)
        except Exception as exc:
            logger.warning("Telemetry disabled (%s)", type(exc).__name__)

    @property
    def is_active(self) -> bool:
        return self._active

    @staticmethod
    def is_forced_disabled(
        interface: Mapping[str, Any], debug_override: bool | None = None
    ) -> bool:
        if os.environ.get("MFW_TELEMETRY_FORCE") == "1":
            return False
        if debug_override is not None:
            return debug_override
        current = interface
        resource_version = str(current.get("version", "") or "")
        if version_disallows_auto_update(resource_version):
            return True
        if version_disallows_auto_update(__version__) or "beta" in __version__.lower():
            return True
        return not (getattr(sys, "frozen", False) or "__compiled__" in globals())

    def _configure(self, channel: int) -> None:
        telemetry = self._interface.get("telemetry", {})
        sentry_config = (
            telemetry.get("sentry", {}) if isinstance(telemetry, Mapping) else {}
        )
        if not isinstance(sentry_config, Mapping):
            sentry_config = {}
        dsn = str(sentry_config.get("dsn", "") or "").strip()
        if not dsn:
            return
        tracing = sentry_config.get("tracing", True) is not False
        sample_rate = parse_unit_interval(
            sentry_config.get("traces_sample_rate", 1.0), default=1.0
        )
        if not tracing:
            sample_rate = 0.0
        self._failure_attachments_sample_rate = parse_unit_interval(
            sentry_config.get("failure_attachments_sample_rate", 1.0),
            default=1.0,
        )

        environment = str(sentry_config.get("environment", "") or "").strip()
        if not environment:
            channel_names = {0: "alpha", 1: "beta", 2: "stable"}
            try:
                environment = channel_names.get(int(channel), "production")
            except (TypeError, ValueError):
                environment = "production"

        project_name = str(self._interface.get("name", "unknown") or "unknown")
        project_version = str(self._interface.get("version", "unknown") or "unknown")
        self._tags = {
            "app.name": project_name,
            "app.version": project_version,
            "client.version": __version__,
        }
        self._user = self._anonymous_machine_id()
        self._sentry = importlib.import_module("sentry_sdk")
        self.want_attachments = should_sample_attachments(
            self._failure_attachments_sample_rate
        )
        self._client = self._sentry.Client(
            dsn=dsn,
            release=f"MFW@{__version__}+{project_name}@{project_version}",
            environment=environment,
            traces_sample_rate=sample_rate,
            # With SDK 2.x, leaving both PII options unset keeps automatic
            # collection disabled. Opting into data_collection={} enables it.
            default_integrations=False,
            auto_enabling_integrations=False,
            shutdown_timeout=1,
        )
        self._tracing = tracing
        self._active = True

    @_scoped
    def on_run_start(
        self,
        task_names: list[str],
        controller: Mapping[str, Any] | None = None,
    ) -> None:
        if not self._active or not self._tracing or self._sentry is None:
            return
        state = self._state
        with self._lock:
            self._finish_run(state, cancelled=True)
            try:
                state.transaction = self._sentry.start_transaction(
                    name="mfw.task_run", op="mfw.run"
                )
                self._set_data(state.transaction, "task_count", len(task_names))
                self._set_data(state.transaction, "tasks", ",".join(task_names))
                if controller:
                    self._set_data(
                        state.transaction, "controller.name", controller.get("name", "")
                    )
                    self._set_data(
                        state.transaction, "controller.type", controller.get("type", "")
                    )
            except Exception as exc:
                logger.debug("创建遥测事务失败: %s", exc)
                state.transaction = None

    @_scoped
    def prepare_task(
        self,
        entry: str,
        option_values: Mapping[str, Any],
        display_name: str | None = None,
    ) -> None:
        if not self._active or not self._tracing:
            return
        state = self._state
        interface = state.interface or self._interface
        options = interface.get("option", {})
        summary = build_task_option_summary(
            option_values, options if isinstance(options, Mapping) else {}
        )
        with self._lock:
            state.pending_tasks[str(entry)].append(
                {"name": str(display_name or entry), "options": summary}
            )

    @_scoped
    def on_task_start(self, task_id: int, entry: str) -> None:
        state = self._state
        if not self._active or not self._tracing or state.transaction is None:
            return
        with self._lock:
            meta = (
                state.pending_tasks[str(entry)].popleft()
                if state.pending_tasks.get(str(entry))
                else {"name": str(entry), "options": {}}
            )
            try:
                span = state.transaction.start_child(op="mfw.task", name=meta["name"])
                self._set_data(span, "task", meta["name"])
                self._set_data(span, "task_id", task_id)
                for key, value in meta["options"].items():
                    self._set_data(span, f"option.{key}", value)
                state.task_spans[task_id] = span
                state.active_task_id = task_id
            except Exception as exc:
                logger.debug("创建任务遥测 Span 失败: %s", exc)

    @_scoped
    def on_task_finished(
        self,
        task_id: int,
        failed: bool = False,
        *,
        status: str | None = None,
    ) -> None:
        state = self._state
        with self._lock:
            span = state.task_spans.pop(task_id, None)
            if span is not None:
                self._finish_span(
                    span, status or ("internal_error" if failed else "ok")
                )
            state.step_starts.pop(task_id, None)
            state.traced_nodes.pop(task_id, None)
            if state.active_task_id == task_id:
                state.active_task_id = None

    @_scoped
    def on_node_event(
        self,
        message: str,
        details: Mapping[str, Any],
    ) -> None:
        if (
            not self._active
            or not self._tracing
            or not should_process_node(message, details)
        ):
            return
        state = self._state
        if message == "Node.Transition":
            self._record_node_transition(state, details)
            return
        task_id = self._coerce_int(details.get("task_id"))
        node_id = self._coerce_int(details.get("node_id"))
        if task_id is None:
            return
        if message == "Node.PipelineNode.Starting":
            with self._lock:
                state.step_starts[task_id] = (node_id, time.monotonic())
        if not resolve_trace(details, message):
            return

        with self._lock:
            state.traced_nodes[task_id] += 1
            if state.traced_nodes[task_id] > MAX_TRACED_NODES_PER_TASK:
                return
            parent = state.task_spans.get(task_id)
            if parent is None and state.active_task_id is not None:
                parent = state.task_spans.get(state.active_task_id)
            if parent is None:
                parent = state.transaction
            if parent is None:
                return

            node_details = details.get("node_details")
            hit_name = (
                node_details.get("name")
                if isinstance(node_details, Mapping)
                and message.startswith("Node.PipelineNode.")
                else None
            )
            node_name = str(hit_name or details.get("name", "") or "")
            if not node_name:
                return
            try:
                span = parent.start_child(op="mfw.node", name=node_name)
                self._set_data(span, "message", message)
                self._set_data(span, "task_id", task_id)
                if node_id is not None:
                    self._set_data(span, "node_id", node_id)
                for key in ("reason", "context_id", "parent_task_id"):
                    value = details.get(key)
                    if value is not None:
                        self._set_data(span, key, value)
                search_node = str(details.get("name", "") or "")
                if hit_name and search_node and search_node != hit_name:
                    self._set_data(span, "search_node", search_node)
                if message == "Node.PipelineNode.Failed":
                    self._set_data(
                        span, "stage", "action" if hit_name else "recognition"
                    )
                started = state.step_starts.get(task_id)
                if started and (node_id is None or started[0] == node_id):
                    self._set_data(
                        span,
                        "duration_ms",
                        int((time.monotonic() - started[1]) * 1000),
                    )
                self._finish_span(
                    span,
                    "internal_error"
                    if message.endswith(".Failed")
                    else "cancelled"
                    if message.endswith(".Cancelled")
                    else "ok",
                )
            except Exception as exc:
                logger.debug("创建节点遥测 Span 失败: %s", exc)

    def _record_node_transition(
        self,
        state: _TraceState,
        details: Mapping[str, Any],
    ) -> None:
        """把最近一次 Node.Transition 写入已有 task span，不新建 span。"""
        with self._lock:
            task_id = self._coerce_int(details.get("task_id"))
            span = state.task_spans.get(task_id) if task_id is not None else None
            if span is None and state.active_task_id is not None:
                span = state.task_spans.get(state.active_task_id)
            if span is None:
                span = state.transaction
            if span is None:
                return
            transition_from = details.get("from")
            transition_to = details.get("to")
            transition_reason = details.get("reason")
            self._set_data(
                span,
                "transition_from",
                "" if transition_from is None else str(transition_from),
            )
            self._set_data(
                span,
                "transition_to",
                "" if transition_to is None else str(transition_to),
            )
            self._set_data(
                span,
                "transition_reason",
                "" if transition_reason is None else str(transition_reason),
            )

    @_scoped
    def on_run_finished(self) -> None:
        state = self._state
        with self._lock:
            self._finish_run(state, cancelled=False)

    @_scoped
    def on_run_failed(
        self,
        *,
        attachments: list[Mapping[str, Any]] | None = None,
        error: str | None = None,
    ) -> None:
        """上报失败 Error Event，并按独立采样率附加诊断文件。"""
        state = self._state
        if self._active and self._sentry is not None:
            try:
                self._capture_failure_event(error, list(attachments or []))
            except Exception:
                logger.warning("Failed to report telemetry error")
        with self._lock:
            self._finish_run(state, failed=True)

    @_scoped
    def on_run_cancelled(self) -> None:
        state = self._state
        with self._lock:
            self._finish_run(state, cancelled=True)

    def shutdown(self) -> None:
        if not self._active:
            return
        if self._state.transaction is not None:
            self.on_run_cancelled()
        self._active = False
        if self._client is None:
            return
        try:
            self._client.close(timeout=1)
        except Exception:
            logger.warning("Telemetry flush failed")

    def on_callback(self, payload: dict) -> None:
        if not self._active or not self._tracing:
            return
        signal_name = payload.get("name")
        if signal_name == "node":
            details = payload.get("details", {})
            if isinstance(details, Mapping) and should_process_node(
                str(payload.get("message", "")), details
            ):
                self.on_node_event(str(payload.get("message", "")), details)
        elif signal_name == "task":
            task_id = self._coerce_int(payload.get("task_id"))
            if task_id is None:
                return
            status = self._coerce_int(payload.get("status"))
            if status == 1:
                self.on_task_start(task_id, str(payload.get("task", "")))
            elif status in (2, 3):
                self.on_task_finished(task_id, failed=status == 3)
            elif status == 4:
                # MaaFw 6.0：外部停止任务后终态为 Cancelled(6000)，通知状态为 4
                self.on_task_finished(task_id, status="cancelled")

    def _capture_failure_event(
        self, error: str | None, extra_attachments: list[Any]
    ) -> None:
        # Shared debug/ is not attributable to a run. Accept only diagnostic
        # bytes collected by this run, sampled before requesting a screenshot.
        if self._sentry is None:
            return
        scope = self._sentry.get_current_scope()
        if self.want_attachments:
            for item in extra_attachments:
                if isinstance(item, Mapping):
                    self._add_scope_attachment(scope, item)
        self._sentry.capture_message(error or "mfw.task_run.failed", level="error")

    @staticmethod
    def _add_scope_attachment(scope: Any, item: Mapping[str, Any]) -> None:
        data = item.get("bytes")
        filename = str(item.get("filename") or "attachment.bin")
        content_type = str(item.get("content_type") or "application/octet-stream")
        if not isinstance(data, (bytes, bytearray)) or not data:
            return
        add = getattr(scope, "add_attachment", None)
        if not callable(add):
            return
        try:
            add(bytes=bytes(data), filename=filename, content_type=content_type)
        except TypeError:
            try:
                add(bytes(data), filename)
            except Exception:
                pass
        except Exception:
            pass

    def _finish_run(
        self, state: _TraceState, cancelled: bool = False, failed: bool = False
    ) -> None:
        if failed:
            result, status = "failed", "internal_error"
        elif cancelled:
            result, status = "cancelled", "cancelled"
        else:
            result, status = "completed", "ok"
        for task_id, span in list(state.task_spans.items()):
            self._finish_span(span, status)
            state.task_spans.pop(task_id, None)
        if state.transaction is not None:
            self._set_data(state.transaction, "result", result)
            self._finish_span(state.transaction, status)
        state.transaction = None
        state.pending_tasks.clear()
        state.active_task_id = None
        state.step_starts.clear()
        state.traced_nodes.clear()

    @staticmethod
    def _set_data(span: Any, key: str, value: Any) -> None:
        try:
            span.set_data(key, value)
        except Exception:
            pass

    @staticmethod
    def _finish_span(span: Any, status: str) -> None:
        try:
            span.set_status(status)
        except Exception:
            pass
        try:
            span.finish()
        except Exception:
            pass

    @staticmethod
    def _coerce_int(value: Any) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _anonymous_machine_id() -> str:
        raw = f"{uuid.getnode()}:{platform.node()}:{platform.system()}"
        return sha256(f"mfw-telemetry-v1:{raw}".encode("utf-8")).hexdigest()


__all__ = [
    "TelemetryService",
    "build_task_option_summary",
    "resolve_trace",
    "should_process_node",
]
