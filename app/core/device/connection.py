"""Connect one target. No task execution, configuration writes or presentation."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from copy import deepcopy
import ctypes
import os
import shlex
import subprocess
import sys
from typing import Callable

from maa.define import (
    MaaAdbInputMethodEnum,
    MaaAdbScreencapMethodEnum,
    MaaMacOSInputMethodEnum,
    MaaMacOSScreencapMethodEnum,
    MaaWin32ScreencapMethodEnum,
)

from app.core.config.locks import ConfigBusy, bundle_lock
from app.core.device.targets import (
    library_path,
    linux_options,
    select_adb,
    select_window,
    target_lock,
)
from app.core.model import CoreError
from app.core.plan import DeviceSpec
from app.core.runner.maafw import MaaFW
from app.core.utils.active_options import is_applicable
from app.core.utils.win32_methods import (
    resolve_win32_input_method,
    resolve_win32_screencap_method,
)


def _admin() -> bool:
    if sys.platform == "win32":
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _launch(path: str, args: str | list) -> int:
    argv = shlex.split(args) if isinstance(args, str) else list(args or [])
    return subprocess.Popen([path, *argv], close_fds=True).pid


def _signed(value: int) -> int:
    return ctypes.c_int64(int(value)).value


def _setup(reason: str):
    return CoreError("DEVICE_SETUP", reason=reason)


def controller_options(spec: DeviceSpec) -> dict:
    name = spec.controller["name"]
    options = spec.controller.get("option")
    fallback = {}
    if isinstance(options, dict) and is_applicable(
        options, name, spec.resource["name"]
    ):
        fallback = options.get(name, {})
    selected = spec.settings.get(name, fallback)
    if not isinstance(selected, dict):
        raise CoreError("INVALID_CONTROLLER")
    return deepcopy(selected)


class Connector:
    """Resolve one DeviceSpec and retain its target reservation until disconnect."""

    def __init__(self, spec: DeviceSpec, native: MaaFW, emit: Callable):
        self.spec = spec
        self.native = native
        self.emit = emit
        self.name = spec.controller["name"]
        self.kind = spec.controller["type"].lower()
        self.defaults = spec.controller.get(self.kind) or {}
        self.options = controller_options(spec)
        self.detected: dict = {}
        self.process_id: int | None = None
        self.target = ""
        self._leases = ExitStack()
        self._stop = asyncio.Event()

    def compatible(self, spec: DeviceSpec) -> bool:
        if self.spec.bundle != spec.bundle or self.spec.controller != spec.controller:
            return False
        # A run may persist its own auto-detection while the preview stays open.
        options = controller_options(spec)
        initial = controller_options(self.spec)
        return options == initial or options == {**initial, **self.detected}

    def close(self):
        self._leases.close()
        self.target = ""

    def _check(self):
        if self._stop.is_set():
            raise CoreError("CANCELLED")

    async def _pause(self, seconds: float):
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=seconds)
        except TimeoutError:
            pass
        self._check()

    async def _reserve(self, target: str):
        if not target or self.target == target:
            return
        self.close()
        try:
            await asyncio.to_thread(self._leases.enter_context, target_lock(target))
        except ConfigBusy as exc:
            raise CoreError("DEVICE_BUSY") from exc
        self.target = target

    async def _call(self, fn, *args) -> bool:
        self._check()
        connected = await asyncio.to_thread(fn, *args)
        self._check()
        return bool(connected)

    async def connect(self, stop: asyncio.Event) -> None:
        self._stop = stop
        self._check()
        fields = {**self.spec.controller, **self.options}
        if fields.get("permission_required") and not _admin():
            raise CoreError("ADMIN_REQUIRED")
        self.emit("device_connecting", controller=self.name, platform=self.kind)
        try:
            if self.kind == "adb":
                connected = await self._adb()
            elif self.kind in ("win32", "gamepad", "macos"):
                connected = await self._desktop()
            else:
                connected = await self._other()
            if not connected:
                raise CoreError("DEVICE_CONNECTION_FAILED")
            self._check()
            await asyncio.to_thread(
                self.native.set_display,
                fields.get("display_short_side"),
                fields.get("display_long_side"),
                fields.get("display_raw"),
            )
            self._check()
            # The input reader holds the bundle until connect returns. A preview
            # can outlive both that reader and the run that opened this device.
            await asyncio.to_thread(
                self._leases.enter_context, bundle_lock(self.spec.bundle)
            )
            self._check()
        except CoreError as exc:
            if exc.code == "DEVICE_SETUP":
                self.emit(
                    "device_setup",
                    controller=self.name,
                    resource=self.spec.resource["name"],
                    **exc.data,
                )
            raise
        except (AttributeError, ImportError) as exc:
            raise CoreError("UNSUPPORTED_CONTROLLER", self.kind) from exc
        except Exception as exc:
            raise CoreError("DEVICE_CONNECTION_FAILED", self.kind) from exc

    async def _launch(self, key: str) -> None:
        self._check()
        self.emit("device_launch", program=key)
        self.process_id = await asyncio.to_thread(
            _launch, self.options[key + "_path"], self.options.get(key + "_params", "")
        )
        self._check()

    async def _poll(self, attempt, retry_interval: int = 3) -> bool:
        """Wait for the configured program, allowing the user to stop at any time."""
        remaining = int(self.options.get("wait_time", 0))
        self._check()
        if remaining <= 0:
            return await attempt()
        while remaining > 0:
            self.emit("device_waiting", seconds=remaining)
            delay = min(retry_interval, remaining)
            await self._pause(delay)
            remaining -= delay
            if await attempt():
                return True
        return False

    async def _adb_attempt(self, *, refresh: bool = False) -> bool:
        self._check()
        # A complete, fixed endpoint is already the user's choice. Full
        # discovery invokes external emulator managers and can block even
        # when the configured ADB endpoint is available. An emulator selected
        # from discovery still needs fresh port, index and PID metadata.
        fixed = self.options.get("adb_path") and self.options.get("address")
        extras = (self.options.get("config") or {}).get("extras", {})
        identified = (
            self.options.get("device_name") or extras.get("ld") or extras.get("mumu")
        )
        if fixed and not refresh and not identified:
            detected = {}
        else:
            try:
                devices = await asyncio.to_thread(self.native.detect_adb)
            except Exception:
                devices = []
            self._check()
            detected = await asyncio.to_thread(select_adb, devices, self.options)
        self._check()
        for key in ("screencap_methods", "input_methods"):
            if key in self.options:
                detected.pop(key, None)
        self.detected = detected
        values = {**self.options, **detected}
        adb = (values.get("adb_path") or "").strip()
        address = (values.get("address") or "").strip()
        if not adb:
            raise _setup("adb_path_empty")
        if not address:
            raise _setup("adb_address_empty")
        if address.endswith(":"):
            raise _setup("adb_port_empty")
        await self._reserve(
            "adb:" + address.lower().replace("localhost:", "127.0.0.1:")
        )
        return await self._call(
            self.native.connect_adb,
            adb,
            address,
            _signed(
                values.get("screencap_methods", MaaAdbScreencapMethodEnum.Default.value)
            ),
            _signed(values.get("input_methods", MaaAdbInputMethodEnum.Default.value)),
            values.get("config") or {},
        )

    async def _adb(self) -> bool:
        try:
            connected = await self._adb_attempt()
        except CoreError as exc:
            if exc.code != "DEVICE_SETUP" or not self.options.get("emulator_path"):
                raise
            connected = False
        if not connected and self.options.get("emulator_path"):
            await self._launch("emulator")

            async def after_launch():
                try:
                    return await self._adb_attempt(refresh=True)
                except CoreError as exc:
                    if exc.code != "DEVICE_SETUP":
                        raise
                    return False

            connected = await self._poll(after_launch)
        if connected:
            await self._pause(5)
        return connected

    async def _find_window(self):
        self._check()
        # Win32 enumeration sends WM_GETTEXT to the current process too. Keep
        # that native call on the host thread to avoid a cross-thread deadlock.
        windows = self.native.detect_win32hwnd("")
        self.detected = select_window(
            windows, self.defaults, self.options, mac=self.kind == "macos"
        )
        return bool(self.detected)

    async def _desktop(self) -> bool:
        if self.kind == "macos" and sys.platform != "darwin":
            raise CoreError("UNSUPPORTED_PLATFORM", self.kind)
        program = str(self.options.get("program_path") or "").strip()
        if self.kind == "win32" and self.options.get("win32_deferred_bind"):
            if program:
                await self._launch("program")
            return await self._win32(None)
        if await self._find_window():
            return await self._bind()
        if not program:
            raise _setup(self.kind + "_program_path_empty")
        await self._launch("program")

        async def after_launch():
            return await self._find_window() and await self._bind()

        return await self._poll(after_launch)

    async def _bind(self):
        hwnd = int(self.detected["hwnd"] or 0)
        if not hwnd:
            raise _setup(
                "macos_window_id_empty"
                if self.kind == "macos"
                else self.kind + "_hwnd_empty"
            )
        await self._reserve(f"window:{hwnd}")
        if self.kind == "win32":
            return await self._win32(hwnd)
        if self.kind == "gamepad":
            screen = self.defaults.get("screencap") or "DXGI_DesktopDup"
            if isinstance(screen, str):
                screen = MaaWin32ScreencapMethodEnum[screen].value
            return await self._call(
                self.native.connect_gamepad,
                hwnd,
                int(self.options.get("gamepad_type") or 0),
                int(screen),
            )
        return await self._call(
            self.native.connect_macos,
            hwnd,
            int(
                self.options.get("macos_screencap_methods")
                or MaaMacOSScreencapMethodEnum.ScreenCaptureKit.value
            ),
            int(
                self.options.get("macos_input_methods")
                or MaaMacOSInputMethodEnum.GlobalEvent.value
            ),
        )

    async def _win32(self, hwnd: int | None):
        cfg = self.defaults

        def control(key):
            return resolve_win32_input_method(
                self.options.get(key + "_input_methods"),
                fallback=cfg.get(key) or cfg.get(key + "_input") or cfg.get("input"),
            )

        screen = resolve_win32_screencap_method(
            self.options.get("win32_screencap_methods"),
            fallback=cfg.get("screencap"),
        )
        return await self._call(
            self.native.connect_win32hwnd,
            hwnd,
            screen,
            control("mouse"),
            control("keyboard"),
        )

    async def _other(self):
        cfg, values = self.defaults, self.options
        if self.kind == "custom":
            library = str(cfg.get("library") or "").strip()
            if not library:
                raise _setup("custom_library_empty")
            if values.get("trust_custom_controller") is not True:
                raise _setup("custom_controller_not_trusted")
            config = cfg.get("config")
            return await self._call(
                self.native.connect_custom_controller,
                str(library_path(self.spec.bundle, library)),
                config if isinstance(config, dict) else {},
            )
        if self.kind == "playcover":
            if sys.platform != "darwin":
                raise CoreError("UNSUPPORTED_PLATFORM", self.kind)
            for key in ("uuid", "address"):
                if not values.get(key):
                    raise _setup(f"playcover_{key}_empty")
            await self._reserve("playcover:" + values["address"])
            return await self._call(
                self.native.connect_playcover, values["address"], values["uuid"]
            )
        if self.kind in ("linux", "wlroots"):
            if not sys.platform.startswith("linux"):
                raise CoreError("UNSUPPORTED_PLATFORM", self.kind)
            if self.kind == "wlroots":
                socket = str(values.get("wlr_socket_path") or "").strip()
                if not socket:
                    raise _setup("wlroots_socket_empty")
                await self._reserve("socket:" + socket)
                return await self._call(
                    self.native.connect_wlroots,
                    socket,
                    bool(cfg.get("use_win32_vk_code")),
                )
            config = linux_options(cfg, values)
            socket = config.get("wlr_socket_path") or config.get("weston_socket_path")
            if socket:
                await self._reserve("socket:" + socket)
            return await self._call(self.native.connect_linux, config)
        raise CoreError("UNSUPPORTED_CONTROLLER", self.kind)
