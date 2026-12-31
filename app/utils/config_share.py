"""配置分享编解码：含资源名与版本头，仅包含任务顺序与任务选项。"""

from __future__ import annotations

import base64
import json
import zlib
from dataclasses import dataclass
from typing import Any

from app.core.item import ConfigItem
from app.core.run_rule import LEGACY_STATE_KEY, STATE_KEY, normalize_run_rule_config
from app.core.utils.option_secret import password_field_names
from app.core.utils.option_values import (
    input_payload,
    option_names,
    saved_branch,
    selected_cases,
    set_selection,
)
from app.utils.version_policy import resource_version_from_interface

MAGIC = "MFWCFG1:"
FORMAT_VERSION = 1


class ConfigShareError(ValueError):
    """分享配置编解码失败。"""


class ConfigShareResourceError(ConfigShareError):
    """分享配置与目标资源包不匹配。"""

    def __init__(self, shared_bundle: str, target_bundle: str):
        self.shared_bundle = shared_bundle
        self.target_bundle = target_bundle
        super().__init__("resource mismatch")


@dataclass(frozen=True)
class ConfigSharePayload:
    bundle: str
    resource_version: str
    tasks: list[dict[str, Any]]


def _public_inputs(definition: dict, entry: Any) -> dict:
    private = password_field_names(definition)
    return {
        key: value
        for key, value in input_payload(entry, definition).items()
        if key not in private and isinstance(value, (str, bool, int, float))
    }


def _public_group(names, saved: dict, definitions: dict) -> dict:
    """Only declared data can travel, including values on inactive branches."""
    result = {}
    for name in option_names(names):
        definition = definitions.get(name)
        if name not in saved or not isinstance(definition, dict):
            continue
        entry = saved[name]
        kind = str(definition.get("type", "select")).lower()
        if kind in ("input", "hotkey"):
            public = _public_inputs(definition, entry)
            if public:
                result[name] = {"value": public}
            continue
        if kind not in ("checkbox", "switch", "select"):
            continue
        value = entry.get("value", entry) if isinstance(entry, dict) else entry
        choices = [case["name"] for case in selected_cases(definition, value)]
        if kind != "checkbox" and not choices:
            continue
        node = {}
        branches = entry.get("branches") if isinstance(entry, dict) else None
        if isinstance(branches, dict):
            for case in definition.get("cases", []):
                key = saved_branch(branches, definition, case["name"])
                group = branches.get(key)
                if isinstance(group, dict):
                    children = _public_group(case.get("option"), group, definitions)
                    if children:
                        node.setdefault("branches", {})[key] = children
        set_selection(node, definition, choices if kind == "checkbox" else choices[0])
        result[name] = node
    return result


def shareable_options(options: dict, *, interface: dict, task_name: str) -> dict:
    """Apply the same privacy policy on export and when importing old share codes."""
    task = next(
        (t for t in interface.get("task", []) if t.get("name") == task_name), {}
    )
    public = _public_group(task.get("option"), options, interface.get("option", {}))
    if "_speedrun_config" in options:
        public["_speedrun_config"] = normalize_run_rule_config(
            options["_speedrun_config"]
        )
    return public


def extract_shareable_tasks(
    config: ConfigItem, interface: dict
) -> list[dict[str, Any]]:
    """从配置中提取可分享的任务列表（排除基础任务）。"""
    tasks: list[dict[str, Any]] = []
    for task in config.tasks:
        if task.is_base_task():
            continue
        entry: dict[str, Any] = {
            "name": task.name,
            "is_checked": task.is_checked,
            "task_option": shareable_options(
                task.task_option, interface=interface, task_name=task.name
            ),
        }
        if task.task_source != "resource":
            entry["task_source"] = task.task_source
        if task.builtin_key:
            entry["builtin_key"] = task.builtin_key
        tasks.append(entry)
    return tasks


def encode_config_tasks(config: ConfigItem, *, interface: dict) -> str:
    """将配置中的任务序列化为可分享的压缩编码字符串。"""
    bundle_name = (config.bundle or "").strip()
    if not bundle_name:
        raise ConfigShareError("missing bundle")

    tasks = extract_shareable_tasks(config, interface)
    payload = {
        "v": FORMAT_VERSION,
        "bundle": bundle_name,
        "resource_version": resource_version_from_interface(interface),
        "tasks": tasks,
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    compressed = zlib.compress(raw, level=9)
    encoded = base64.urlsafe_b64encode(compressed).decode("ascii")
    return MAGIC + encoded


def _normalize_tasks(tasks: Any) -> list[dict[str, Any]]:
    if not isinstance(tasks, list):
        raise ConfigShareError("invalid tasks")

    normalized: list[dict[str, Any]] = []
    for entry in tasks:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        task_option = entry.get("task_option", {})
        if not isinstance(task_option, dict):
            task_option = {}
        item: dict[str, Any] = {
            "name": name.strip(),
            "is_checked": bool(entry.get("is_checked", True)),
            "task_option": {
                key: value
                for key, value in task_option.items()
                if key not in (STATE_KEY, LEGACY_STATE_KEY)
            },
        }
        task_source = entry.get("task_source")
        if isinstance(task_source, str) and task_source.strip():
            item["task_source"] = task_source.strip()
        builtin_key = entry.get("builtin_key")
        if isinstance(builtin_key, str) and builtin_key.strip():
            item["builtin_key"] = builtin_key.strip()
        normalized.append(item)
    return normalized


def decode_share_payload(text: str) -> ConfigSharePayload:
    """解析分享编码字符串。"""
    text = (text or "").strip()
    if not text.startswith(MAGIC):
        raise ConfigShareError("invalid magic prefix")

    try:
        compressed = base64.urlsafe_b64decode(text[len(MAGIC) :].encode("ascii"))
        raw = zlib.decompress(compressed)
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ConfigShareError("decode failed") from exc

    if not isinstance(payload, dict):
        raise ConfigShareError("invalid payload")
    if payload.get("v") != FORMAT_VERSION:
        raise ConfigShareError("unsupported version")

    bundle = payload.get("bundle")
    if not isinstance(bundle, str) or not bundle.strip():
        raise ConfigShareError("missing bundle header")
    resource_version = payload.get("resource_version", "")
    if resource_version is None:
        resource_version = ""
    if not isinstance(resource_version, str):
        resource_version = str(resource_version)

    tasks = _normalize_tasks(payload.get("tasks"))
    return ConfigSharePayload(
        bundle=bundle.strip(),
        resource_version=resource_version.strip(),
        tasks=tasks,
    )


def validate_share_for_import(
    payload: ConfigSharePayload,
    *,
    target_bundle: str,
    target_resource_version: str,
) -> tuple[str, str] | None:
    """校验分享内容与目标资源包是否匹配。

    跨资源直接拒绝；跨版本返回 (shared_version, target_version) 供 UI 警告，但允许继续。
    """
    shared_bundle = (payload.bundle or "").strip()
    bundle = (target_bundle or "").strip()
    if not shared_bundle or not bundle:
        raise ConfigShareError("missing bundle for validation")
    if shared_bundle != bundle:
        raise ConfigShareResourceError(shared_bundle, bundle)

    shared_version = (payload.resource_version or "").strip()
    target_version = (target_resource_version or "").strip()
    if shared_version != target_version:
        return shared_version, target_version
    return None
