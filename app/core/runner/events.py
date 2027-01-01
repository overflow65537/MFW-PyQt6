"""Copy native callbacks at the source and deliver them on the owning loop."""

from __future__ import annotations

import asyncio
from collections import deque
from copy import deepcopy
import logging
from threading import Lock
import time

from app.core.model import Event
from app.core.service.telemetry_service import TelemetryService

logger = logging.getLogger(__name__)


# These fields are defined by the protocol. A short password can overlap a
# status code or an ID, and str.replace would turn StrEnum members into str.
_EVENT_METADATA = frozenset(
    {
        "phase",
        "outcome",
        "code",
        "decision",
        "level",
        "connection_id",
        "platform",
        "task_ids",
        "event",
    }
)
_NATIVE_METADATA = frozenset(
    {
        "name",
        "message",
        "phase",
        "coordinates",
        "display",
        "connection_id",
        "task_id",
    }
)


class Events:
    def __init__(self, config_id: str, run_id: str | None, on_event):
        self.config_id = config_id
        self.run_id = run_id
        self.task_id: str | None = None
        self.connection_id: str | None = None
        self.on_event = on_event
        self.secrets: tuple[str, ...] = ()
        self._sequence = 0

    def scrub_text(self, value: str) -> str:
        for secret in self.secrets:
            value = value.replace(secret, "******")
        return value

    def scrub(self, value):
        if not self.secrets:
            return value
        if isinstance(value, str):
            return self.scrub_text(value)
        if isinstance(value, dict):
            return {key: self.scrub(v) for key, v in value.items()}
        elif isinstance(value, (tuple, list)):
            return [self.scrub(v) for v in value]
        return value

    def scrub_native(self, payload: dict) -> dict:
        if not self.secrets:
            return payload
        return {
            key: value if key in _NATIVE_METADATA else self.scrub(value)
            for key, value in payload.items()
        }

    def _public_data(self, kind: str, data: dict) -> dict:
        data = deepcopy(data)
        if self.secrets:
            for key, value in data.items():
                if kind == "native" and key == "payload":
                    data[key] = self.scrub_native(value)
                elif key not in _EVENT_METADATA:
                    data[key] = self.scrub(value)
        return data

    def emit(self, kind: str, *, image: bytes | None = None, **data):
        if not self.on_event:
            return
        self._sequence += 1
        try:
            event = Event(
                kind,
                self.config_id,
                self.run_id,
                self._sequence,
                self.task_id,
                self._public_data(kind, data),
                image,
            )
            self.on_event(event)
        except Exception as exc:
            logger.warning("Event consumer failed (%s)", type(exc).__name__)


class NativeCallbacks:
    """Drain outstanding messages explicitly before settling the corresponding job."""

    def __init__(self, events: Events, telemetry: TelemetryService, translate):
        self.events = events
        self.telemetry = telemetry
        self.translate = translate
        self._pending = deque()
        self._lock = Lock()
        self._loop = asyncio.get_running_loop()
        self._closed = False

    def push(self, payload: dict):
        with self._lock:
            if self._closed:
                return
            self._pending.append(deepcopy(payload))
            if len(self._pending) == 1:
                self._loop.call_soon_threadsafe(self.drain)

    def drain(self):
        with self._lock:
            pending, self._pending = self._pending, deque()
        for payload in pending:
            try:
                self._deliver(payload)
            except Exception as exc:
                logger.warning("Callback processing failed (%s)", type(exc).__name__)

    def close(self):
        with self._lock:
            self._closed = True
        self.drain()

    def _deliver(self, payload: dict):
        kind = payload.get("name")
        if kind in ("task", "node"):
            self.telemetry.on_callback(self.events.scrub_native(payload))
        if kind == "node":
            # The native details may contain screenshots, raw overrides or OCR text.
            details = payload.get("details", {})
            payload["details"] = {
                k: details[k] for k in ("name", "task_id", "node_id") if k in details
            }
        elif kind == "context":
            payload["details"] = self.translate(payload.get("details", ""))
        elif kind == "recognition_roi":
            payload.update(
                connection_id=self.events.connection_id,
                coordinates="controller",
                timestamp=time.monotonic(),
            )
        elif kind == "agent":
            self.events.emit(
                "agent_log", index=payload["index"], text=payload["details"]
            )
            return
        self.events.emit("native", payload=payload)
