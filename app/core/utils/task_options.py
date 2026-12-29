"""普通任务的选项默认值与增量补全，供配置服务和独立运行快照共用。"""

from collections.abc import Iterator
from copy import deepcopy
from typing import Any

from app.core.item import TaskItem
from app.core.utils.option_checkbox import clamp_checkbox_selection


def build_option_defaults(names: list[str], definitions: dict) -> dict[str, dict]:
    """只生成 interface 声明的选项，不包含运行规则或运行状态。"""
    return {
        name: _option_default(definitions[name], definitions)
        for name in names
        if definitions.get(name)
    }


def _option_default(option: dict, definitions: dict) -> dict:
    hotkeys = option.get("hotkeys")
    if isinstance(hotkeys, list) and hotkeys:
        return {
            "value": {
                key["name"]: str(key.get("default", "") or "")
                for key in hotkeys
                if isinstance(key, dict) and key.get("name")
            }
        }

    inputs = option.get("inputs")
    if isinstance(inputs, list) and inputs:
        values = {}
        for field in inputs:
            name = field.get("name")
            if not name:
                continue
            if field.get("password"):
                values[name] = ""
                continue
            value = field.get("default", "")
            if field.get("pipeline_type") == "int":
                try:
                    value = int(value) if value else 0
                except (ValueError, TypeError):
                    pass
            values[name] = value
        return {"value": values}

    cases = option.get("cases")
    if not cases:
        return {}
    selected = option.get("default_case")
    if (option.get("type") or "select").lower() == "checkbox":
        if isinstance(selected, str):
            selected = [selected]
        selected = clamp_checkbox_selection(selected or [], option)
    elif not selected or not any(case.get("name") == selected for case in cases):
        selected = cases[0].get("name", "")

    result = {"value": selected}
    branches = {}
    for case in cases:
        names = case.get("option")
        if isinstance(names, str):
            names = [names]
        if not isinstance(names, list):
            continue
        branch = case.get("name", "")
        children = build_option_defaults(
            [name for name in names if isinstance(name, str)], definitions
        )
        for child in children.values():
            child.setdefault("value", {})
            if not _is_selected(branch, selected):
                child["hidden"] = True
        if children:
            branches[branch] = children
    if branches:
        result["branches"] = branches
    return result


def _is_selected(case: str, value: Any) -> bool:
    return case in value if isinstance(value, list) else case == value


def _switch_key(value: Any) -> str:
    """表单保存的 Yes/No 需要与 interface 中的 yes、y、no、n 对应。"""
    key = str(value).strip().lower()
    if key in {"yes", "y", "true", "1", "on"}:
        return "Yes"
    if key in {"no", "n", "false", "0", "off"}:
        return "No"
    return str(value)


def _fill_options(
    saved: dict, defaults: dict, definitions: dict, unread: list[str]
) -> None:
    """以选项和字段的键是否存在为准，保留空值、用户选择和旧版输入格式。"""
    for name, template in defaults.items():
        if name not in saved:
            saved[name] = deepcopy(template)
            unread.append(name)
            continue

        entry = saved[name]
        default_value = template.get("value")
        if isinstance(default_value, dict):
            # 表单对激活分支的输入框直接保存字段字典，其他情况用 value 包装。
            values = entry.get("value", entry) if isinstance(entry, dict) else entry
            if isinstance(values, dict):
                for key, value in default_value.items():
                    if key not in values:
                        values[key] = deepcopy(value)
                        unread.append(name)
            continue

        if isinstance(entry, dict) and "value" not in entry and "value" in template:
            entry["value"] = deepcopy(default_value)
            unread.append(name)
        if not template.get("branches"):
            continue
        # 旧配置可直接用标量或数组保存选择，新分支需要包装成 value + branches。
        if not isinstance(entry, dict):
            entry = saved[name] = {"value": entry}
        branches = entry.setdefault("branches", {})
        if not isinstance(branches, dict):
            continue
        is_switch = (definitions[name].get("type") or "").lower() == "switch"
        selected = entry.get("value")
        for case, children in template["branches"].items():
            key = case
            if is_switch:
                canonical = _switch_key(case)
                if case not in branches and canonical in branches:
                    key = canonical
                active = canonical == _switch_key(selected)
            else:
                active = _is_selected(case, selected)
            group = branches.setdefault(key, {})
            if not isinstance(group, dict):
                continue
            before = len(unread)
            _fill_options(group, children, definitions, unread)
            if len(unread) == before:
                continue
            # 仅当分支有新增内容时，按父项实际选择校正可见性，包括新增字段的祖先。
            for child_name in children:
                child = group[child_name]
                if not isinstance(child, dict):
                    continue
                if active:
                    child.pop("hidden", None)
                else:
                    child["hidden"] = True


def option_names(defaults: dict) -> Iterator[str]:
    """枚举一组顶层选项及其所有分支中的子选项。"""
    for name, template in defaults.items():
        yield name
        for children in template.get("branches", {}).values():
            yield from option_names(children)


def sync_task_options(
    tasks: list[TaskItem], interface: dict, defaults: dict | None = None
) -> bool:
    """补齐已有任务，返回是否需要保存。按任务实例记录未读，按名称复用模板。"""
    definitions = {task["name"]: task for task in interface.get("task", [])}
    options = interface.get("option", {})
    templates = {}
    changed = False
    for task in tasks:
        if task.is_base_task():
            continue
        definition = definitions.get(task.name)
        if not definition or definition.get("builtin_key", "") != task.builtin_key:
            continue
        if task.name not in templates:
            names = definition.get("option", [])
            if defaults is None:
                templates[task.name] = build_option_defaults(names, options)
            else:
                # TaskService 的模板还包含 _speedrun_config，仅取任务声明的选项。
                cached = defaults[task.name]
                templates[task.name] = {
                    name: cached[name] for name in names if name in cached
                }
        template = templates[task.name]
        if not isinstance(task.task_option, dict):
            task.task_option = {}
            changed = True
        added: list[str] = []
        _fill_options(task.task_option, template, options, added)
        if task.unread_options or added:
            valid = set(option_names(template))
            unread = list(
                dict.fromkeys(
                    name for name in [*task.unread_options, *added] if name in valid
                )
            )
            if added or unread != task.unread_options:
                task.unread_options = unread
                changed = True
    return changed
