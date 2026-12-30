"""Resolve platform-specific targets from an explicit controller selection."""

from __future__ import annotations

import hashlib
from pathlib import Path
import re
import tempfile

from maa.define import MaaLinuxInputMethodEnum as LinuxInput
from maa.define import MaaLinuxScreencapMethodEnum as LinuxScreen

from app.core.config.locks import execution_lock
from app.core.model import CoreError
from app.utils.controller_utils import ControllerHelper


def window_owner(hwnd) -> int:
    import sys

    if sys.platform != "win32" or not hwnd:
        return 0
    import ctypes

    pid = ctypes.c_ulong()
    ctypes.windll.user32.GetWindowThreadProcessId(
        ctypes.c_void_p(int(hwnd)), ctypes.byref(pid)
    )
    return pid.value


def target_lock(identity: str):
    """Known hardware identities are shared across configurations and processes."""
    digest = hashlib.sha256(identity.encode()).hexdigest()
    return execution_lock(Path(tempfile.gettempdir()) / "mfw-devices", digest)


def library_path(bundle: Path, library: str) -> Path:
    return (bundle / library.replace("{PROJECT_DIR}", str(bundle))).resolve()


def _ld(config: dict) -> dict:
    return (config.get("config") or {}).get("extras", {}).get("ld") or {}


def same_emulator(old: dict, new: dict) -> bool:
    def base(device):
        return device.get("device_name", "").partition("(")[0].strip()

    if not old.get("adb_path") or not base(old):
        return True
    if Path(old["adb_path"]) != Path(new["adb_path"]):
        return False
    if base(old) == base(new):
        return True
    # LDPlayer reports a new PID on restart. Compare the install path as well.
    first, second = _ld(old), _ld(new)
    if not (first or second):
        return False
    if (
        first.get("path")
        and second.get("path")
        and Path(first["path"]) != Path(second["path"])
    ):
        return False
    return re.sub(r"\[\d+\]", "", base(old)) == re.sub(r"\[\d+\]", "", base(new))


def select_adb(devices, saved: dict) -> dict:
    matches = []
    for device in devices:
        config = device.config or {}
        pid = _ld({"config": config}).get("pid", _ld(saved).get("pid"))
        index = ControllerHelper.resolve_emulator_index(device, ld_pid=pid)
        label = device.name if index is None else f"{device.name}[{index}]"
        info = {
            "device_name": f"{label}({device.address})",
            "adb_path": str(device.adb_path),
            "address": device.address,
            "screencap_methods": int(device.screencap_methods),
            "input_methods": int(device.input_methods),
            "config": config,
        }
        if same_emulator(saved, info):
            if info["address"] == saved.get("address"):
                return info
            matches.append(info)
    return matches[0] if matches else {}


def select_window(windows, options: dict, saved: dict, *, mac: bool = False) -> dict:
    def title(raw):
        return re.sub(r"[(（\[【].*?[)）\]】]", "", raw or "").strip()

    try:
        name_pattern = re.compile(
            options.get("title_regex" if mac else "window_regex") or ""
        )
        class_pattern = re.compile(options.get("class_regex") or "")
    except re.error as exc:
        raise CoreError("INVALID_WINDOW_FILTER") from exc

    matches = [
        w
        for w in windows
        if name_pattern.search(w.window_name or "")
        and class_pattern.search(w.class_name or "")
    ]
    if not matches:
        return {}
    old = title(saved.get("device_name"))
    window = next(
        (w for w in matches if old and title(w.window_name) == old), matches[0]
    )
    info = {
        "hwnd": str(window.hwnd),
        "class_name": window.class_name,
        "window_name": window.window_name,
        "device_name": f"{window.window_name or 'Unknown Window'}({window.hwnd})",
    }
    if mac:
        info["window_id"] = info["hwnd"]
    return info


def linux_options(defaults: dict, saved: dict) -> dict:
    values = {**defaults, **{k: v for k, v in saved.items() if v is not None}}

    def resolve(name, default):
        value = values.get(name, saved.get(name + "_method"))
        if value is None or not str(value).strip():
            return int(default.value)
        for key, member in type(default).__members__.items():
            if key == "Null":
                continue
            if str(value).strip().lower() in (key.lower(), str(member.value)):
                return int(member.value)
        raise CoreError("DEVICE_SETUP", reason=f"linux_{name}_invalid")

    screen = resolve("screencap", LinuxScreen.PipeWire)
    control = resolve("input", LinuxInput.Libei)
    wlr = str(values.get("wlr_socket_path") or "").strip()
    weston = str(values.get("weston_socket_path") or "").strip()
    if not wlr and (
        screen in (LinuxScreen.Wlr.value, LinuxScreen.ExtImage.value)
        or control == LinuxInput.Wlr.value
    ):
        raise CoreError("DEVICE_SETUP", reason="linux_wlr_socket_empty")
    if not weston and screen == LinuxScreen.Weston.value:
        raise CoreError("DEVICE_SETUP", reason="linux_weston_socket_empty")
    config = {
        "screencap_method": screen,
        "input_method": control,
        "use_win32_vk_code": str(values.get("use_win32_vk_code")).strip().lower()
        in ("1", "true", "yes", "on"),
    }
    if wlr:
        config["wlr_socket_path"] = wlr
    if weston:
        config["weston_socket_path"] = weston
    for key in (
        "pw_socket_fd",
        "pw_node_id",
        "uinput_screen_width",
        "uinput_screen_height",
        "uinput_path",
        "eis_socket_path",
    ):
        if values.get(key) not in (None, ""):
            config[key] = values[key]
    return config
