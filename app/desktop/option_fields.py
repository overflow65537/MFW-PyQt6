"""Resolve one path against the current schema before changing a copied tree."""

import re
from copy import deepcopy

from app.core.utils.active_options import switch_key
from app.core.utils.option_checkbox import get_checkbox_limits
from app.core.utils.option_secret import encrypt_secret_text
from app.desktop.contracts import FormField


class InvalidInput(ValueError):
    """Keep invalid user text in the original draft until corrected."""


class InvalidField(ValueError):
    """The field, its active parent branch, or the submitted value is invalid."""


def _active(spec, value):
    if value is None:
        value = spec.get("default_case")
    if value is None:
        value = next((o["name"] for o in spec.get("options", [])), None)
    normalize = switch_key if spec.get("type") == "switch" else str
    values = value if isinstance(value, list) else [value]
    return {normalize(v) for v in values}


def _entry(group, name):
    node = group.get(name, {})
    if not isinstance(node, dict):
        node = {"value": node}
    group[name] = node
    return node


def locate(schema: dict, values: dict, field: FormField):
    """Walk option/case/option names and reject even valid but inactive siblings."""
    path = field.path
    if not path or len(path) % 2 != 1:
        raise InvalidField
    spec = schema.get(path[0])
    node = _entry(values, path[0])
    for case, name in zip(path[1::2], path[2::2], strict=True):
        if not isinstance(spec, dict) or case not in _active(spec, node.get("value")):
            raise InvalidField
        child = spec.get("children", {}).get(case)
        children = child if isinstance(child, list) else [child]
        branches = node.setdefault("branches", {})
        if spec["type"] == "switch" and case not in branches:
            alias = next((key for key in branches if switch_key(key) == case), None)
            if alias is not None:
                branches[case] = branches.pop(alias)
        spec = next(
            (x for x in children if isinstance(x, dict) and x.get("name") == name), None
        )
        node = _entry(branches.setdefault(case, {}), name)
    if not isinstance(spec, dict) or not field.kind or spec.get("type") != field.kind:
        raise InvalidField
    inputs = spec.get("inputs", spec.get("hotkeys", []))
    part = spec
    if inputs or field.part:
        part = next((v for v in inputs if v.get("name", path[-1]) == field.part), None)
        if part is None:
            raise InvalidField
    if bool(part.get("password")) != field.secret:
        raise InvalidField
    return node, spec, part


def _validate(spec, part, value):
    kind = spec["type"]
    if kind in ("input", "inputs", "hotkey"):
        pattern = part.get("verify")
        if not isinstance(value, str) or (
            value and pattern and not re.match(pattern, value)
        ):
            raise InvalidInput
        return
    names = [v["name"] for v in spec.get("options", [])]
    if kind == "checkbox":
        if not isinstance(value, list) or not all(v in names for v in value):
            raise InvalidField
        minimum, maximum = get_checkbox_limits({**spec, "cases": spec["options"]})
        if len(value) != len(set(value)) or len(value) < minimum:
            raise InvalidField
        if maximum is not None and len(value) > maximum:
            raise InvalidField
    elif kind not in ("switch", "combobox") or value not in names:
        raise InvalidField


def patch_value(schema, values, field, value, *, display=False):
    """Return just the changed root. Display overlays may include invalid text."""
    if not field.path:
        raise InvalidField
    root = field.path[0]
    patch = {root: deepcopy(values.get(root, {}))}
    node, spec, part = locate(schema, patch, field)
    if not display:
        _validate(spec, part, value)
        if field.secret:
            value = encrypt_secret_text(value)
    if field.part:
        group = node.get("value")
        if not isinstance(group, dict):
            # Legacy inputs can be stored directly or as one scalar.
            group = {
                k: node.pop(k)
                for k in list(node)
                if k not in ("hidden", "value", "branches")
            }
        group[field.part] = value
        node["value"] = group
    else:
        node["value"] = value
        active = _active(spec, value)
        for key, branch in node.get("branches", {}).items():
            if spec["type"] == "switch":
                key = switch_key(key)
            for child in branch.values():
                if isinstance(child, dict):
                    if key in active:
                        child.pop("hidden", None)
                    else:
                        child["hidden"] = True
    node.pop("hidden", None)
    return patch
