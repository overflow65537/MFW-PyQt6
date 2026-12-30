"""Return independent device descriptions to editors and other hosts."""

from copy import deepcopy

from app.core.runner.maafw import MaaFW
from app.utils.controller_utils import ControllerHelper


def discover_devices(
    controller_type: str, unknown_window: str = "Unknown Window"
) -> dict:
    """按控制器类型收集设备映射，供搜索下拉框使用。"""
    device_mapping: dict = {}
    ctrl_type = controller_type.lower()
    if ctrl_type == "adb":
        devices = MaaFW.detect_adb()
        for device in devices:
            # 尝试从设备 config 中携带的 ld pid 反查雷电序号
            ld_pid = (
                (getattr(device, "config", {}) or {})
                .get("extras", {})
                .get("ld", {})
                .get("pid")
            )
            device_index = ControllerHelper.resolve_emulator_index(
                device, ld_pid=ld_pid
            )
            display_name = (
                f"{device.name}[{device_index}]({device.address})"
                if device_index is not None
                else f"{device.name}({device.address})"
            )
            # 自动生成 ADB 控制器（模拟器）运行路径和参数
            adb_path_str = str(device.adb_path) if device.adb_path else None
            emulator_path, emulator_params = (
                ControllerHelper.generate_emulator_launch_info(
                    device.name, device_index, adb_path_str
                )
            )

            device_mapping[display_name] = {
                "name": device.name,
                "adb_path": str(device.adb_path),
                "address": device.address,
                "screencap_methods": int(device.screencap_methods),
                "input_methods": int(device.input_methods),
                "config": deepcopy(device.config),
                "device_index": device_index,
                "emulator_path": emulator_path,
                "emulator_params": emulator_params,
            }

    elif ctrl_type in ("win32", "macos"):
        devices = MaaFW.detect_win32hwnd("")
        for device in devices:
            entry = {
                "window_name": device.window_name,
                "class_name": device.class_name,
                "hwnd": str(device.hwnd),
            }
            if ctrl_type == "macos":
                entry["window_id"] = str(device.hwnd)
            window_title = device.window_name or unknown_window
            device_mapping[f"{window_title}({device.hwnd})"] = entry

    return _sanitize_device_mapping(device_mapping)


def _sanitize_device_mapping(device_mapping: dict) -> dict:
    # Convert all integer values that might exceed 64-bit signed limits to strings
    safe_mapping = {}
    for key, value in device_mapping.items():
        safe_value = value.copy()

        # Special handling for adb device config which might contain large integers
        if "config" in safe_value and isinstance(safe_value["config"], dict):
            for config_key, config_value in safe_value["config"].items():
                if isinstance(config_value, int) and not (
                    -9223372036854775808 <= config_value <= 9223372036854775807
                ):
                    safe_value["config"][config_key] = str(config_value)

        # Handle any other large integer fields we might have missed
        for field, field_value in list(safe_value.items()):
            if isinstance(field_value, int) and not (
                -9223372036854775808 <= field_value <= 9223372036854775807
            ):
                safe_value[field] = str(field_value)

        safe_mapping[key] = safe_value
    return safe_mapping
