"""Controller field schema, persisted defaults and UI aliases for all platforms."""

import sys

import jsonc
from maa.define import (
    MaaAdbInputMethodEnum,
    MaaAdbScreencapMethodEnum,
    MaaMacOSInputMethodEnum,
    MaaMacOSScreencapMethodEnum,
    MaaWin32InputMethodEnum,
    MaaWin32ScreencapMethodEnum,
)

from app.core.utils.win32_methods import (
    coerce_method_int,
    enum_method_aliases,
    normalize_method_name,
    resolve_method_value,
    resolve_win32_input_method,
    resolve_win32_screencap_method,
)
from app.desktop.contracts import ControllerProfile

_FIELDS = {
    "adb": (
        "adb_path",
        "address",
        "auto_fill_emulator_launch",
        "emulator_path",
        "emulator_params",
        "adb_wait_time",
    ),
    "win32": (
        "hwnd",
        "program_path",
        "program_params",
        "win32_wait_time",
        "win32_deferred_bind",
    ),
    "gamepad": (
        "gamepad_hwnd",
        "gamepad_program_path",
        "gamepad_program_params",
        "gamepad_wait_time",
        "gamepad_type",
    ),
    "playcover": ("playcover_address",),
    "wlroots": ("wlroots_socket_path",),
    "macos": (
        "macos_window_id",
        "macos_program_path",
        "macos_program_params",
        "macos_wait_time",
    ),
    "custom": ("trust_custom_controller",),
    "linux": ("linux_wlr_socket_path", "linux_weston_socket_path", "use_win32_vk_code"),
}
_ADVANCED = {
    "adb": ("screencap_methods", "input_methods", "config"),
    "win32": (
        "mouse_input_methods",
        "keyboard_input_methods",
        "win32_screencap_methods",
    ),
    "macos": ("macos_screencap_methods", "macos_input_methods"),
}
_PLATFORMS = {
    "win32": ("win32", "gamepad"),
    "darwin": ("playcover", "macos"),
    "linux": ("linux", "wlroots"),
}
ALIASES = {
    "gamepad_hwnd": "hwnd",
    "gamepad_program_path": "program_path",
    "gamepad_program_params": "program_params",
    "playcover_address": "address",
    "wlroots_socket_path": "wlr_socket_path",
    "linux_wlr_socket_path": "wlr_socket_path",
    "linux_weston_socket_path": "weston_socket_path",
    "macos_window_id": "window_id",
    "macos_program_path": "program_path",
    "macos_program_params": "program_params",
    **{
        f"{kind}_wait_time": "wait_time"
        for kind in ("adb", "win32", "gamepad", "macos")
    },
}
BOOLEAN_FIELDS = {
    "auto_fill_emulator_launch",
    "win32_deferred_bind",
    "trust_custom_controller",
    "use_win32_vk_code",
}


def method_options(enum, *, include_default=False):
    members = enum.__members__
    choices = {}
    if include_default and "Default" in members:
        choices["default"] = int(members["Default"].value)
    choices.update(
        {
            key: int(member.value)
            for key, member in members.items()
            if key not in ("Null", "All", "Default")
        }
    )
    return choices


METHODS = {
    "mouse_input_methods": method_options(MaaWin32InputMethodEnum),
    "keyboard_input_methods": method_options(MaaWin32InputMethodEnum),
    "win32_screencap_methods": method_options(MaaWin32ScreencapMethodEnum),
    "screencap_methods": method_options(
        MaaAdbScreencapMethodEnum, include_default=True
    ),
    "input_methods": method_options(MaaAdbInputMethodEnum, include_default=True),
    "macos_screencap_methods": method_options(MaaMacOSScreencapMethodEnum),
    "macos_input_methods": method_options(MaaMacOSInputMethodEnum),
    "gamepad_type": {"Xbox360": 0, "DualShock4": 1},
}


def _mac_value(enum, value):
    return resolve_method_value(
        value, aliases=enum_method_aliases(enum), default=0, zero_is_missing=False
    )


def _first(spec, *keys):
    return next((spec[k] for k in keys if spec.get(k) not in ("", None)), None)


def _gamepad(value):
    if coerce_method_int(value) in (0, 1):
        return int(value)
    return int(normalize_method_name(str(value)) in ("dualshock4", "ds4"))


def _defaults(kind, spec):
    program = {"program_path": "", "program_params": "", "wait_time": 30}
    if kind == "win32":
        general = _first(spec, "input", "input_method", "input_methods")
        screen = _first(
            spec,
            "screencap",
            "screencap_method",
            "screencap_methods",
            "screenshot",
            "screen_cap",
        )
        return {
            **program,
            "hwnd": "",
            "win32_deferred_bind": False,
            "mouse_input_methods": resolve_win32_input_method(
                _first(spec, "mouse", "mouse_input"), fallback=general
            ),
            "keyboard_input_methods": resolve_win32_input_method(
                _first(spec, "keyboard", "keyboard_input"), fallback=general
            ),
            "win32_screencap_methods": resolve_win32_screencap_method(screen),
        }
    if kind == "gamepad":
        return {
            **program,
            "hwnd": "",
            "gamepad_type": _gamepad(spec.get("gamepad_type")),
        }
    if kind == "macos":
        return {
            **program,
            "window_id": "",
            "macos_screencap_methods": _mac_value(
                MaaMacOSScreencapMethodEnum, spec.get("screencap")
            ),
            "macos_input_methods": _mac_value(
                MaaMacOSInputMethodEnum, spec.get("input")
            ),
        }
    if kind == "adb":
        return {
            "adb_path": "",
            "address": "",
            "auto_fill_emulator_launch": False,
            "emulator_path": "",
            "emulator_params": "",
            "wait_time": 30,
            "screencap_methods": 0,
            "input_methods": 0,
            "config": "{}",
        }
    if kind == "linux":
        return {
            "wlr_socket_path": str(spec.get("wlr_socket_path") or ""),
            "weston_socket_path": str(spec.get("weston_socket_path") or ""),
            "use_win32_vk_code": bool(spec.get("use_win32_vk_code")),
        }
    if kind == "playcover":
        return {"uuid": spec.get("uuid", "maa.playcover"), "address": ""}
    if kind == "wlroots":
        return {"wlr_socket_path": ""}
    if kind == "custom":
        return {"trust_custom_controller": False}
    return {}


def profile_for(info):
    kind = str(info.get("type", "")).lower()
    raw = info.get(kind)
    spec = {str(k).lower(): v for k, v in raw.items()} if isinstance(raw, dict) else {}
    return ControllerProfile(
        name=info["name"],
        label=info.get("label") or info["name"],
        kind=kind,
        description=info.get("description") or "",
        icon=info.get("icon") or "",
        requires_admin=bool(info.get("permission_required")),
        defaults=_defaults(kind, spec),
        fields=_FIELDS.get(kind, ()),
        advanced=_ADVANCED.get(kind, ()),
        class_regex=spec.get("class_regex") or "",
        window_regex=spec.get("window_regex") or "",
        title_regex=spec.get("title_regex") or "",
    )


def controller_profiles(interface, platform=None):
    platform = platform or sys.platform
    allowed = {
        "adb",
        "custom",
        *_PLATFORMS.get("linux" if platform.startswith("linux") else platform, ()),
    }
    return tuple(
        profile_for(info)
        for info in interface.get("controller", [])
        if info.get("name") and str(info.get("type", "")).lower() in allowed
    )


def project_controller(profile, saved):
    """Return display keys only. Reading a default never triggers persistence."""
    stored = {**profile.defaults, **saved}
    fields = {}
    for name in (*profile.fields, *profile.advanced):
        key = ALIASES.get(name, name)
        value = stored.get(key)
        if key == "window_id":
            value = value or stored.get("hwnd", "")
        elif key == "wait_time":
            value = max(0, coerce_method_int(value) or 0)
        elif key == "gamepad_type":
            value = _gamepad(value)
        elif key in ("mouse_input_methods", "keyboard_input_methods"):
            value = resolve_win32_input_method(value, fallback=profile.defaults[key])
        elif key == "win32_screencap_methods":
            value = resolve_win32_screencap_method(
                value, fallback=profile.defaults[key]
            )
        elif isinstance(value, dict):
            value = jsonc.dumps(value)
        fields[name] = value
    return fields
