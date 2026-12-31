#   This file is part of MFW-ChainFlow Assistant.

#   MFW-ChainFlow Assistant is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as published
#   by the Free Software Foundation, either version 3 of the License,
#   or (at your option) any later version.

#   MFW-ChainFlow Assistant is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty
#   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See
#   the GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with MFW-ChainFlow Assistant. If not, see <https://www.gnu.org/licenses/agpl-3.0.html>.

#   Contact: err.overflow@gmail.com
#   Copyright (C) 2024-2025  MFW-ChainFlow Assistant. All rights reserved.

"""
MFW-ChainFlow Assistant
MFW-ChainFlow Assistant 外部通知单元
作者:weinibuliu，overflow65537,FDrag0n
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from threading import Condition

from PySide6.QtCore import QThread, Signal

from app.common.signal_bus import signalBus
from app.utils.logger import logger
from app.utils.network_error_helper import (
    NetworkErrorCategory,
    NetworkErrorInfo,
    classify_request_exception,
    format_notice_result_message,
    notice_network_error,
)
from app.utils.notice_channels import Code
from app.utils.notice_content import NoticePayload
from app.utils.notice_settings import Destination


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    channel: str
    code: Code
    error: NetworkErrorInfo | None = None

    @property
    def category(self) -> NetworkErrorCategory | None:
        return self.error.category if self.error else None

    @property
    def message(self) -> str:
        return format_notice_result_message(self.channel, self.code, cached=self.error)


def deliver(target: Destination, payload: NoticePayload) -> DeliveryResult:
    channel = target.channel
    try:
        code = channel.send(target.values, payload)
        return DeliveryResult(channel.name, code)
    except Exception as exc:  # noqa: BLE001 - normalize all protocol failures here
        # Exception text and response bodies can contain tokens, URLs or messages.
        category = (
            NetworkErrorCategory.TIMEOUT
            if isinstance(exc, TimeoutError)
            else classify_request_exception(exc)
        )
        if category == NetworkErrorCategory.UNKNOWN:
            return DeliveryResult(channel.name, Code.UNKNOWN_ERROR)
        return DeliveryResult(
            channel.name, Code.NETWORK_ERROR, notice_network_error(channel.name, category)
        )


@dataclass(frozen=True, slots=True)
class _Request:
    target: Destination
    payload: NoticePayload = field(repr=False)
    request_id: str


class NoticeSendThread(QThread):
    """One FIFO. Its head remains pending for the duration of the network call."""

    test_finished = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("NoticeSendThread")
        self._changed = Condition()
        self._pending: deque[_Request] = deque()
        self._closing = False

    def add_task(
        self, target: Destination, payload: NoticePayload, *, request_id=""
    ) -> bool:
        if not isinstance(target, Destination):
            return False
        with self._changed:
            if self._closing:
                return False
            if not self.isRunning():
                self.start()
            self._pending.append(_Request(target, payload, request_id))
            self._changed.notify_all()
            return True

    def _send(self, request: _Request):
        result = deliver(request.target, request.payload)
        success = result.code == Code.SUCCESS
        if not success:
            logger.warning(
                "Notification failed: %s (%s)",
                result.channel,
                result.category or result.code.name,
            )
        signalBus.info_bar_requested.emit(
            "success" if success else "warning", result.message
        )

    def run(self):
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._pending or self._closing)
                if not self._pending:
                    return
                request = self._pending[0]
            try:
                self._send(request)
            except (RuntimeError, TypeError, ValueError) as exc:
                logger.warning("Notification reporting failed (%s)", type(exc).__name__)
            finally:
                with self._changed:
                    self._pending.popleft()
                    self._changed.notify_all()
                if request.request_id:
                    self.test_finished.emit(request.request_id)
                del request

    def is_idle(self) -> bool:
        with self._changed:
            return not self._pending

    def wait_until_idle(self, timeout: float = 5.0) -> bool:
        with self._changed:
            return self._changed.wait_for(lambda: not self._pending, timeout)

    def stop(self, timeout_ms: int | None = None) -> bool:
        """Close admission first. A timed-out caller may safely wait again."""
        with self._changed:
            self._closing = True
            self._changed.notify_all()
        return self.wait() if timeout_ms is None else self.wait(timeout_ms)


send_thread = NoticeSendThread()


def broadcast_enabled_notices(
    channels: tuple[Destination, ...], payload: NoticePayload
):
    for target in channels:
        if not send_thread.add_task(target, payload):
            logger.warning("Notification queue closed for %s", target.channel.name)
