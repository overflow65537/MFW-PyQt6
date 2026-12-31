"""Synchronous local IPC client used by secondary application processes."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress

from app.ipc.protocol import (
    MAX_IPC_PAYLOAD,
    IpcCommand,
    IpcProtocolError,
    IpcRequest,
    IpcResponse,
    IpcStatus,
    decode_response,
    encode_request,
)
from app.utils.logger import logger


class LocalIpcClient:
    def __init__(
        self,
        server_name: str,
        *,
        connect_ms: int = 800,
        response_ms: int = 5000,
    ) -> None:
        self.server_name = str(server_name)
        self.connect_ms = int(connect_ms)
        self.response_ms = int(response_ms)

    def send_command(
        self, request: IpcRequest, *, before_send: Callable[[], bool] | None = None
    ) -> IpcResponse:
        try:
            from PySide6.QtNetwork import QLocalSocket
        except Exception as exc:  # noqa: BLE001 - report Qt loading failures over IPC
            return IpcResponse(
                status=IpcStatus.ERROR,
                request_id=request.request_id,
                code="transport_unavailable",
                message=str(exc),
            )

        socket = QLocalSocket()
        try:
            socket.connectToServer(self.server_name)
            if not socket.waitForConnected(self.connect_ms):
                return IpcResponse(
                    status=IpcStatus.ERROR,
                    request_id=request.request_id,
                    code="connect_failed",
                    message=socket.errorString(),
                )
            # After connecting, this socket cannot be redirected to a successor.
            # Let verification errors propagate instead of reporting a timeout.
            if before_send is not None and not before_send():
                return IpcResponse(
                    status=IpcStatus.ERROR,
                    request_id=request.request_id,
                    code="endpoint_changed",
                )
            return self._exchange(socket, request)
        finally:
            with suppress(Exception):
                socket.disconnectFromServer()

    def _exchange(self, socket, request: IpcRequest) -> IpcResponse:
        try:
            payload = encode_request(request)
            size = socket.write(payload)
            socket.flush()
            # A local server can reply before flush() returns. Waiting for
            # another write/read notification then produces a false failure.
            if size != len(payload) or (
                socket.bytesToWrite()
                and not socket.waitForBytesWritten(self.connect_ms)
            ):
                return IpcResponse(
                    status=IpcStatus.ERROR,
                    request_id=request.request_id,
                    code="write_failed",
                    message=socket.errorString(),
                )

            buffer = bytearray()
            while b"\n" not in buffer:
                if not socket.bytesAvailable() and not socket.waitForReadyRead(
                    self.response_ms
                ):
                    return IpcResponse(
                        status=IpcStatus.ERROR,
                        request_id=request.request_id,
                        code="response_timeout",
                        message=socket.errorString(),
                    )
                buffer.extend(bytes(socket.readAll()))
                if len(buffer) > MAX_IPC_PAYLOAD + 1:
                    return IpcResponse(
                        status=IpcStatus.ERROR,
                        request_id=request.request_id,
                        code="payload_too_large",
                    )

            frame, _, _rest = bytes(buffer).partition(b"\n")
            response = decode_response(frame)
            if response.request_id != request.request_id:
                return IpcResponse(
                    status=IpcStatus.ERROR,
                    request_id=request.request_id,
                    code="request_id_mismatch",
                )
            return response
        except IpcProtocolError as exc:
            logger.debug("IPC response protocol error: %s", exc)
            return IpcResponse(
                status=IpcStatus.ERROR,
                request_id=request.request_id,
                code=exc.code,
                message=exc.message,
            )
        except Exception as exc:  # noqa: BLE001 - convert transport errors to IPC responses
            logger.debug("IPC client error: %s", exc)
            return IpcResponse(
                status=IpcStatus.ERROR,
                request_id=request.request_id,
                code="transport_error",
                message=str(exc),
            )

    def activate(self) -> IpcResponse:
        return self.send_command(IpcRequest(IpcCommand.ACTIVATE))

    def switch_config(self, config_id: str) -> IpcResponse:
        return self.send_command(
            IpcRequest(IpcCommand.SWITCH_CONFIG, {"config_id": config_id})
        )

    def run(
        self,
        config_id: str | None = None,
        *,
        force_restart: bool = False,
    ) -> IpcResponse:
        return self.send_command(
            IpcRequest(
                IpcCommand.RUN,
                {
                    "config_id": config_id,
                    "force_restart": bool(force_restart),
                },
            )
        )

    def stop(self, config_id: str | None = None) -> IpcResponse:
        return self.send_command(IpcRequest(IpcCommand.STOP, {"config_id": config_id}))

    def shutdown(
        self, reason: str = "user", *, before_send: Callable[[], bool] | None = None
    ) -> IpcResponse:
        return self.send_command(
            IpcRequest(IpcCommand.SHUTDOWN, {"reason": reason}),
            before_send=before_send,
        )

    def status(self) -> IpcResponse:
        return self.send_command(IpcRequest(IpcCommand.STATUS))
