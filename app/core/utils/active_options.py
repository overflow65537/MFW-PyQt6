"""PI 选项的取值和分支匹配规则。"""

from copy import deepcopy
from dataclasses import dataclass
from typing import Any


def switch_key(value: Any) -> str:
    """表单统一使用 Yes/No，兼容 PI 短名称与历史取值。"""
    key = str(value).strip().lower()
    if key in {"yes", "y", "true", "1", "on", "是"}:
        return "Yes"
    if key in {"no", "n", "false", "0", "off", "否"}:
        return "No"
    return str(value)


def selection_name(value: Any) -> str:
    """兼容旧配置将控制器名或资源名包装在 value 中的格式。"""
    if isinstance(value, dict):
        value = value.get("value")
    return str(value or "").strip()


def _names(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        return [name for name in value if isinstance(name, str) and name]
    return []


def is_applicable(definition: dict, controller: str, resource: str) -> bool:
    """上下文尚未选定时不过滤。"""
    for field, current in (("controller", controller), ("resource", resource)):
        allowed = _names(definition.get(field))
        if current and allowed and current.casefold() not in {
            name.strip().casefold() for name in allowed
        }:
            return False
    return True


@dataclass(frozen=True)
class OptionResolver:
    """从当前声明出发选择生效的值，不修改保存的选项树。"""

    interface: dict
    controller: str
    resource: str

    def resolve(self, names: Any, saved: dict) -> dict:
        if not isinstance(saved, dict):
            return {}
        definitions = self.interface.get("option", {})
        result = {}
        for name in _names(names):
            definition = definitions.get(name)
            if name not in saved or not isinstance(definition, dict):
                continue
            if not is_applicable(definition, self.controller, self.resource):
                continue
            entry = saved[name]
            if not isinstance(entry, dict):
                result[name] = entry
                continue
            # hidden 是旧表单的快照，重新按当前资源、父项和 case 声明推导。
            active = dict(entry)
            active.pop("hidden", None)
            branches = active.pop("branches", None)
            if isinstance(branches, dict):
                children = self._active_branches(definition, active.get("value"), branches)
                if children:
                    active["branches"] = children
            result[name] = active
        return result

    def _active_branches(self, definition: dict, value: Any, branches: dict) -> dict:
        normalize = switch_key if str(definition.get("type")).lower() == "switch" else str
        selected = {normalize(v) for v in value} if isinstance(value, list) else {normalize(value)}
        active = {}
        for case in definition.get("cases", []):
            name = case.get("name")
            if not name or normalize(name) not in selected:
                continue
            # 历史数据可用声明名或表单规范名作为分支键。
            key = normalize(name)
            group = branches.get(key, branches.get(name, {}))
            children = self.resolve(case.get("option"), group)
            if children:
                active[key] = children
        return active

    def for_task(self, name: str, saved: dict) -> dict:
        task = next((t for t in self.interface.get("task", []) if t.get("name") == name), {})
        return self.resolve(task.get("option"), saved)

    def settings(self, saved: dict) -> dict:
        names = _names(self.interface.get("global_option"))
        for section in self.interface.get("setting", []):
            names.extend(_names(section.get("option")))
        return self.resolve(names, saved)

    def for_scope(self, scope: str, saved: dict) -> dict:
        current = self.resource if scope == "resource" else self.controller
        for item in self.interface.get(scope, []):
            if str(item.get("name", "")).casefold() == current.casefold():
                return self.resolve(item.get("option"), saved)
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
