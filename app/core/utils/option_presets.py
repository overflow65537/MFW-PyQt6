"""Apply flat PI preset values to an independent, branch-preserving editor tree."""

from collections import Counter

from app.core.utils.option_checkbox import clamp_checkbox_selection
from app.core.utils.option_secret import strip_password_fields_from_preset
from app.core.utils.option_values import (
    is_wrapped_input,
    option_names,
    saved_branch,
    selected_cases,
    set_selection,
)
from app.core.utils.task_options import with_option_defaults


def preset_options(owner: dict, saved: dict, preset: dict, definitions: dict) -> dict:
    """Resolve parents first. A flat child key updates only its selected branches."""
    names = option_names(owner.get("option"))
    result = with_option_defaults(names, saved, definitions)

    def apply(keys, values, path):
        for name in keys:
            if name in path or name not in values or name not in definitions:
                continue
            spec = definitions[name]
            kind = str(spec.get("type", "select")).lower()
            node = values[name]
            raw = preset.get(name)
            if kind in ("input", "hotkey"):
                if not isinstance(raw, dict):
                    continue
                fields = {part["name"] for part in spec.get(kind + "s", [])}
                safe = strip_password_fields_from_preset(spec, raw)
                current = node["value"] if is_wrapped_input(node, spec) else node
                if not isinstance(current, dict):
                    continue
                current.update(
                    {
                        k: v
                        for k, v in safe.items()
                        if k in fields and isinstance(v, str)
                    }
                )
                continue

            if not isinstance(node, dict):
                node = values[name] = {"value": node}
            if kind == "checkbox" and isinstance(raw, list):
                set_selection(node, spec, clamp_checkbox_selection(raw, spec))
            elif kind in ("select", "switch") and isinstance(raw, str):
                matched = selected_cases(spec, raw)
                if matched:
                    set_selection(node, spec, matched[0]["name"])
            branches = node.get("branches", {})
            for case in selected_cases(spec, node.get("value")):
                key = saved_branch(branches, spec, case["name"])
                children = branches.get(key)
                if isinstance(children, dict):
                    apply(option_names(case.get("option")), children, (*path, name))

    apply(names, result, ())
    return result


def pretask_entry(options: dict, index: int) -> dict:
    """Keep the original declaration index even when earlier rows are filtered out."""
    entries = options.setdefault("pretask_entries", [])
    while len(entries) <= index:
        entries.append({"options": {}})
    if not isinstance(entries[index], dict):
        entries[index] = {"options": {}}
    return entries[index]


def apply_pretask_preset(options: dict, preset: dict, interface: dict) -> None:
    rows = preset.get("pretask")
    if not isinstance(rows, list):
        return
    declarations = interface.get("pretask", [])
    counts = Counter(item.get("name") for item in declarations)
    by_name = {
        row["name"]: row
        for row in rows
        if isinstance(row, dict) and row.get("name") and counts[row["name"]] == 1
    }
    for index, item in enumerate(declarations):
        row = by_name.get(item.get("name"))
        entry = pretask_entry(options, index)
        entry["enabled"] = bool(row and row.get("enabled", True))
        if row and isinstance(row.get("option"), dict):
            entry["options"] = preset_options(
                item,
                entry.get("options", {}),
                row["option"],
                interface.get("option", {}),
            )
