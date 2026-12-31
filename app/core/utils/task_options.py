"""普通任务的选项默认值与增量补全，供配置服务和独立运行快照共用。"""

from collections.abc import Iterator
from copy import deepcopy

from app.core.item import TaskItem
from app.core.utils.option_values import (
    branch_key,
    default_selection,
    is_wrapped_input,
    option_names,
    saved_branch,
    set_selection,
)


def build_option_defaults(
    names: list[str], definitions: dict, path: tuple[str, ...] = (),
) -> dict[str, dict]:
    """只生成 interface 声明的选项，不包含运行规则或运行状态。"""
    return {
        name: _option_default(definitions[name], definitions, (*path, name))
        for name in option_names(names)
        if name not in path and definitions.get(name)
    }


def _option_default(option: dict, definitions: dict, path: tuple[str, ...]) -> dict:
    kind = str(option.get("type", "select")).lower()
    if kind in ("input", "hotkey"):
        return {"value": {
            part["name"]: "" if part.get("password") else part.get("default", "")
            for part in option.get(kind + "s", ()) if part.get("name")
        }}

    cases = option.get("cases")
    if not cases:
        return {}
    selected = default_selection(option)
    branches = {}
    for case in cases:
        children = build_option_defaults(case.get("option"), definitions, path)
        if children:
            branches[case["name"]] = children
    node = {"branches": branches} if branches else {}
    set_selection(node, option, selected)
    return node


def _fill_options(
    saved: dict, defaults: dict, definitions: dict, unread: list[tuple[str, ...]],
    prefix: tuple[str, ...] = (),
) -> None:
    """以选项和字段的键是否存在为准，保留空值、用户选择和旧版输入格式。"""
    for name, template in defaults.items():
        if name not in saved:
            saved[name] = deepcopy(template)
            unread.append((*prefix, name))
            continue

        entry = saved[name]
        default_value = template.get("value")
        if isinstance(default_value, dict):
            # 表单对激活分支的输入框直接保存字段字典，其他情况用 value 包装。
            values = entry["value"] if is_wrapped_input(entry, definitions[name]) else entry
            if isinstance(values, dict):
                for key, value in default_value.items():
                    if key not in values:
                        values[key] = deepcopy(value)
                        unread.append((*prefix, name))
            continue

        if isinstance(entry, dict) and "value" not in entry and "value" in template:
            entry["value"] = deepcopy(default_value)
            unread.append((*prefix, name))
        if not template.get("branches"):
            continue
        # 旧配置可直接用标量或数组保存选择，新分支需要包装成 value + branches。
        if not isinstance(entry, dict):
            entry = saved[name] = {"value": entry}
        branches = entry.setdefault("branches", {})
        if not isinstance(branches, dict):
            continue
        definition = definitions[name]
        selected = entry.get("value")
        for case, children in template["branches"].items():
            key = saved_branch(branches, definition, case)
            group = branches.setdefault(key, {})
            if not isinstance(group, dict):
                continue
            before = len(unread)
            branch = branch_key(definition, case)
            _fill_options(group, children, definitions, unread, (*prefix, name, branch))
            if len(unread) != before:
                set_selection(entry, definition, selected)


def with_option_defaults(names: list[str], saved: dict, definitions: dict) -> dict:
    """Fill an isolated option tree without recording unread editor state."""
    values = deepcopy(saved) if isinstance(saved, dict) else {}
    _fill_options(values, build_option_defaults(names, definitions), definitions, [])
    return values


def option_paths(
    tree: dict, definitions: dict, prefix: tuple[str, ...] = (),
) -> Iterator[tuple[str, ...]]:
    """使用父选项、分支和值的完整路径区分同名子项。"""
    for name, entry in tree.items():
        yield (*prefix, name)
        if not isinstance(entry, dict):
            continue
        for case, children in entry.get("branches", {}).items():
            branch = branch_key(definitions.get(name, {}), case)
            yield from option_paths(children, definitions, (*prefix, name, branch))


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
            names = option_names(definition.get("option"))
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
        added: list[tuple[str, ...]] = []
        _fill_options(task.task_option, template, options, added)
        if task.unread_options or added:
            valid = set(option_paths(template, options))
            existing = [tuple(p) for p in task.unread_option_paths if p[-1] in task.unread_options]
            tracked = {p[-1] for p in existing}
            # 旧配置只存名称，优先沿用名称，新增分支则精确记录路径。
            paths = list(dict.fromkeys(p for p in [*existing, *added] if p in valid))
            valid_names = {p[-1] for p in valid} - tracked
            valid_names.update(p[-1] for p in paths)
            unread = list(dict.fromkeys(
                name for name in [*task.unread_options, *(p[-1] for p in added)]
                if name in valid_names
            ))
            nested_names = {p[-1] for p in paths if len(p) > 1}
            nested = [list(p) for p in paths if p[-1] in nested_names]
            if added or unread != task.unread_options or nested != task.unread_option_paths:
                task.unread_options = unread
                task.unread_option_paths = nested
                changed = True
    return changed
