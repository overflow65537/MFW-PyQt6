"""按当前控制器、资源和父项选择生效的选项。"""

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from app.core.utils.option_values import (
    branch_key,
    input_payload,
    option_names,
    saved_branch,
    selected_cases,
)
from app.core.utils.task_options import with_option_defaults


def selection_name(value: Any) -> str:
    """兼容旧配置将控制器名或资源名包装在 value 中的格式。"""
    if isinstance(value, dict):
        value = value.get("value")
    return str(value or "").strip()


def is_applicable(definition: dict, controller: str, resource: str) -> bool:
    """上下文尚未选定时不过滤。"""
    for field, current in (("controller", controller), ("resource", resource)):
        allowed = option_names(definition.get(field))
        if (
            current
            and allowed
            and current.casefold() not in {name.strip().casefold() for name in allowed}
        ):
            return False
    return True


@dataclass(frozen=True)
class OptionResolver:
    """从当前声明出发选择生效的值，不修改保存的选项树。"""

    interface: dict
    controller: str
    resource: str

    def resolve(self, names: Any, saved: dict, path: tuple[str, ...] = ()) -> dict:
        if not isinstance(saved, dict):
            return {}
        definitions = self.interface.get("option", {})
        result = {}
        for name in option_names(names):
            definition = definitions.get(name)
            if name in path or name not in saved or not isinstance(definition, dict):
                continue
            if not is_applicable(definition, self.controller, self.resource):
                continue
            entry = saved[name]
            kind = str(definition.get("type", "select")).lower()
            if kind in ("input", "hotkey"):
                result[name] = {"value": input_payload(entry, definition)}
                continue
            if kind == "checkbox":
                raw = entry.get("value") if isinstance(entry, dict) else entry
                # Filter removed and repeated names, but never hide an over-limit violation.
                choices = [case["name"] for case in selected_cases(definition, raw)]
                entry = (
                    {**entry, "value": choices} if isinstance(entry, dict) else choices
                )
            if not isinstance(entry, dict):
                result[name] = deepcopy(entry)
                continue
            # hidden 是旧表单的快照，重新按当前资源、父项和 case 声明推导。
            active = {
                k: deepcopy(v)
                for k, v in entry.items()
                if k not in ("hidden", "branches")
            }
            branches = entry.get("branches")
            if isinstance(branches, dict):
                children = self._active_branches(
                    definition, active.get("value"), branches, (*path, name)
                )
                if children:
                    active["branches"] = children
            result[name] = active
        return result

    def _active_branches(
        self, definition: dict, value: Any, branches: dict, path: tuple
    ) -> dict:
        active = {}
        for case in selected_cases(definition, value):
            name = case["name"]
            key = saved_branch(branches, definition, name)
            children = self.resolve(case.get("option"), branches.get(key, {}), path)
            if children:
                active[branch_key(definition, name)] = children
        return active

    def effective(self, names: Any, saved: dict) -> dict:
        """Fill missing values on a copy, including scopes never opened in the UI."""
        names = option_names(names)
        current = {k: saved[k] for k in names if isinstance(saved, dict) and k in saved}
        values = with_option_defaults(names, current, self.interface.get("option", {}))
        return self.resolve(names, values)

    def for_task(self, name: str, saved: dict) -> dict:
        task = next(
            (t for t in self.interface.get("task", []) if t.get("name") == name), {}
        )
        return self.effective(task.get("option"), saved)

    def settings(self, saved: dict) -> dict:
        names = option_names(self.interface.get("global_option"))
        for section in self.interface.get("setting", []):
            names.extend(option_names(section.get("option")))
        return self.effective(names, saved)

    def for_scope(self, scope: str, saved: dict) -> dict:
        current = self.resource if scope == "resource" else self.controller
        for item in self.interface.get(scope, []):
            if str(item.get("name", "")).casefold() == current.casefold():
                return self.effective(item.get("option"), saved)
        return {}


def merge_option_edits(saved: dict, edits: dict) -> dict:
    """只合并表单提交的分支，保留被资源或控制器过滤的子项。"""
    result = dict(saved)
    for name, value in edits.items():
        previous = saved.get(name)
        branches = previous.get("branches") if isinstance(previous, dict) else None
        if not isinstance(branches, dict) or not isinstance(value, dict):
            result[name] = value
            continue
        merged = deepcopy(branches)
        for case, group in value.get("branches", {}).items():
            if isinstance(group, dict):
                merged[case] = merge_option_edits(merged.get(case, {}), group)
        result[name] = {**value, "branches": merged}
    return result
