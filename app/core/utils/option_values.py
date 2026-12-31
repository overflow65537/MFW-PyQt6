"""PI 字段、选择值和分支键的纯函数，供默认值、编辑与运行共用。"""

import re
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from app.core.utils.option_checkbox import clamp_checkbox_selection


def switch_key(value: Any) -> str:
    """表单统一使用 Yes/No，兼容 PI 短名称与历史取值。"""
    key = str(value).strip().lower()
    if key in {"yes", "y", "true", "1", "on", "是"}:
        return "Yes"
    if key in {"no", "n", "false", "0", "off", "否"}:
        return "No"
    return str(value)


def option_names(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        return [name for name in value if isinstance(name, str) and name]
    return []


def branch_key(definition: dict, case: Any) -> str:
    return (
        switch_key(case)
        if str(definition.get("type")).lower() == "switch"
        else str(case)
    )


def selected_cases(definition: dict, value: Any) -> list[dict]:
    """Keep declaration order and count each valid choice only once."""
    choices = value if isinstance(value, list) else [value]
    selected = {
        branch_key(definition, v) for v in choices if isinstance(v, (str, int, bool))
    }
    return [
        case
        for case in definition.get("cases", ())
        if case.get("name") and branch_key(definition, case["name"]) in selected
    ]


def default_selection(definition: dict):
    """The form and defaults must choose the same case before the first edit."""
    default = definition.get("default_case")
    if str(definition.get("type")).lower() == "checkbox":
        return clamp_checkbox_selection(option_names(default), definition)
    cases = selected_cases(definition, default) or definition.get("cases", [])
    return cases[0]["name"] if cases else None


def valid_input(part: dict, value: str) -> bool:
    """Shared by typing, pickers and the final field save."""
    pattern = part.get("verify")
    if not isinstance(value, str):
        return False
    try:
        return not pattern or bool(re.match(pattern, value))
    except (TypeError, re.error):
        return False


def is_wrapped_input(entry: Any, definition: Mapping) -> bool:
    """旧配置可能直接保存字段字典，此时 value 也是合法的输入框名称。"""
    if not isinstance(entry, dict) or "value" not in entry:
        return False
    if isinstance(entry["value"], dict):
        return True
    fields = definition.get("inputs", definition.get("hotkeys", []))
    return not any(field.get("name") == "value" for field in fields)


def input_payload(entry: Any, definition: dict) -> dict:
    """Read a wrapped, flat or legacy scalar input through its declared field names."""
    parts = definition.get("inputs", definition.get("hotkeys", []))
    keys = [part["name"] for part in parts if part.get("name")]
    values = entry["value"] if is_wrapped_input(entry, definition) else entry
    if isinstance(values, dict):
        return {key: deepcopy(values[key]) for key in keys if key in values}
    if len(keys) == 1:
        return {keys[0]: values}
    return {}


def saved_branch(branches: dict, definition: dict, case: str) -> str:
    """Reuse the exact saved branch even when a switch declaration changed spelling."""
    canonical = branch_key(definition, case)
    if canonical in branches:
        return canonical
    if case not in branches and canonical in ("Yes", "No"):
        return next(
            (k for k in branches if branch_key(definition, k) == canonical), case
        )
    return case


def set_selection(node: dict, definition: dict, value: Any) -> None:
    """Update the legacy hidden snapshot for downstream readers of saved files."""
    node["value"] = value
    selected = value if isinstance(value, list) else [value]
    active = {branch_key(definition, v) for v in selected}
    for key, group in node.get("branches", {}).items():
        if not isinstance(group, dict):
            continue
        for child in group.values():
            if isinstance(child, dict):
                if branch_key(definition, key) in active:
                    child.pop("hidden", None)
                else:
                    child["hidden"] = True
