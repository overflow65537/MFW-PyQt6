"""PI option overrides from a resolved tree, in declaration order."""

import logging
import re
from copy import deepcopy
from typing import Any

from app.common.constants import _RESOURCE_
from app.core.model import CoreError
from app.core.utils.active_options import (
    OptionResolver,
    selection_name,
)
from app.core.utils.hotkey_keycode import (
    hotkey_key_to_code,
    resolve_controller_type,
    split_hotkey_combo,
)
from app.core.utils.option_secret import decrypt_input_values
from app.core.utils.option_values import is_wrapped_input, saved_branch, selected_cases

logger = logging.getLogger(__name__)


def _deep_merge_dict(target: dict, source: dict) -> None:
    for key, value in source.items():
        if isinstance(target.get(key), dict) and isinstance(value, dict):
            _deep_merge_dict(target[key], value)
        else:
            target[key] = deepcopy(value)


def _extract_option_value_and_children(
    option_value: Any,
    options: dict | None = None,
    option_name: str | None = None,
) -> tuple[Any, dict | None]:
    """Read both PI values and the client's wrapped value + branches format."""
    if not isinstance(option_value, dict) or "value" not in option_value:
        return option_value, None
    value = option_value["value"]
    if options and option_name:
        spec = options.get(option_name, {})
        if str(spec.get("type")).lower() in ("input", "hotkey"):
            if not is_wrapped_input(option_value, spec):
                return option_value, None
        elif isinstance(value, dict):
            logger.error("选项 value 字段类型异常 | option_name=%s", option_name)
    branches = option_value.get("branches")
    return value, branches if isinstance(branches, dict) else {}


def _convert_input(value: Any, field: dict):
    kind = field.get("pipeline_type")
    if kind == "bool":
        return str(value).strip().lower() in ("true", "1", "yes", "on")
    if kind in ("int", "float"):
        try:
            return int(value) if kind == "int" else float(value)
        except (TypeError, ValueError):
            logger.warning("类型转换失败，目标类型 %s", kind)
    return str(value)


def _hotkey_code(
    field: str, combo: str, suffix: str, controller_type: str | None
) -> int:
    primary, modifiers = split_hotkey_combo(combo)
    if suffix.startswith("modifier"):
        index = int(suffix[-1]) - 1
        if index >= len(modifiers) or str(controller_type).lower() == "harmonyos":
            raise CoreError(
                "INVALID_OPTION", f"{field}.{suffix}", name=field, reason=suffix
            )
        primary = modifiers[index]
    code = hotkey_key_to_code(primary, controller_type)
    # A is the valid code 0 on macOS.
    if code is None:
        raise CoreError(
            "INVALID_OPTION", field, name=field, reason="unsupported_hotkey"
        )
    return code


def _render_template(
    definition: dict, values: dict, controller_type: str | None
) -> dict:
    """Replace tokens in the original template only. Embedded tokens stay text."""
    hotkey = str(definition.get("type")).lower() == "hotkey"
    fields = definition.get("hotkeys" if hotkey else "inputs", ())
    if not hotkey:
        values = decrypt_input_values(definition, values)
    # Map exact tokens to fields so equal text in distinct fields cannot leak types.
    tokens = {}
    for field in fields:
        name = field["name"]
        tokens["{" + name + "}"] = (field, "")
        if hotkey:
            for suffix in ("primary", "modifier1", "modifier2"):
                tokens["{" + name + "}." + suffix] = (field, suffix)
                tokens.setdefault("{" + name + "." + suffix + "}", (field, suffix))
    template = definition.get("pipeline_override", {})
    if not tokens:
        return deepcopy(template)
    pattern = re.compile(
        "|".join(map(re.escape, sorted(tokens, key=len, reverse=True)))
    )

    def replace(token: str, exact: bool):
        field, suffix = tokens[token]
        name = field["name"]
        value = values.get(
            name, "" if field.get("password") else field.get("default", "")
        )
        if hotkey:
            return _hotkey_code(name, str(value), suffix, controller_type)
        return _convert_input(value, field) if exact else str(value)

    def render(obj):
        if isinstance(obj, dict):
            return {key: render(item) for key, item in obj.items()}
        if isinstance(obj, list):
            return [render(item) for item in obj]
        if not isinstance(obj, str):
            return obj
        if obj in tokens:
            return replace(obj, True)
        return pattern.sub(lambda match: str(replace(match[0], False)), obj)

    return {key: render(value) for key, value in template.items()}


def merge_overrides(
    target: dict, definitions: dict, options: dict, controller_type: str | None
):
    """Apply a layer of already filtered options. Later siblings win."""
    for name, entry in options.items():
        definition = definitions.get(name)
        if not definition or (isinstance(entry, dict) and entry.get("hidden")):
            continue
        value, branches = _extract_option_value_and_children(entry, definitions, name)
        kind = str(definition.get("type", "select")).lower()
        if kind in ("input", "hotkey"):
            if isinstance(value, dict):
                _deep_merge_dict(
                    target, _render_template(definition, value, controller_type)
                )
            continue
        for case in selected_cases(definition, value):
            _deep_merge_dict(target, case.get("pipeline_override", {}))
            if branches:
                children = branches.get(
                    saved_branch(branches, definition, case["name"])
                )
                if isinstance(children, dict):
                    merge_overrides(target, definitions, children, controller_type)


def get_controller_option_pipeline_override(
    interface: dict, controller_task_option: dict
) -> dict:
    name = selection_name(controller_task_option.get("controller_type"))
    options = OptionResolver(interface, name, "").for_scope(
        "controller", controller_task_option.get("controller_options", {})
    )
    return get_pipeline_override_from_task_option(
        interface,
        options,
        controller_type=resolve_controller_type(
            interface, name, controller_task_option
        ),
    )


def get_pipeline_override_from_task_option(
    interface: dict,
    task_options: dict,
    task_id: str | None = None,
    setting_options: dict | None = None,
    global_options: dict | None = None,
    controller_type: str | None = None,
) -> dict:
    """Compatibility entry for callers that already selected the active task options."""
    target = {}
    definitions = interface.get("option", {})
    if task_id == _RESOURCE_:
        settings = setting_options if setting_options is not None else global_options
        merge_overrides(target, definitions, settings or {}, controller_type)
        task_options = task_options.get("resource_options", {})
    merge_overrides(target, definitions, task_options, controller_type)
    return target
