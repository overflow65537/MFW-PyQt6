from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional

import jsonc

from app.common.constants import _CONTROLLER_, _PRETASK_, _RESOURCE_, POST_ACTION
from app.core.item import TaskItem
from app.core.run_rule import (
    STATE_KEY,
    default_state,
    normalize_state,
)
from app.core.utils.active_options import (
    is_applicable,
    merge_option_edits,
    selection_name,
)
from app.core.utils.option_presets import pretask_entry
from app.core.utils.option_secret import mask_option_tree
from app.desktop.controller_fields import ALIASES, profile_for
from app.desktop.option_forms import OptionForms
from app.desktop.signals import EditorSignals
from app.desktop.task_service import TaskService

_CONTROLLER_BASE_FIELDS = {
    "controller_type",
    "controller_options",
    "gpu",
    "agent_timeout",
    "agent_embedded",
    "custom",
}

_POST_ACTION_DEFAULTS: Dict[str, Any] = {
    "none": True,
    "shutdown": False,
    "close_controller": False,
    "close_software": False,
    "run_other": False,
    "run_program": False,
    "always_run": False,
    "target_config": "",
    "program_path": "",
    "program_args": "",
}
_POST_ACTION_KEYS = frozenset(_POST_ACTION_DEFAULTS)
_POST_ACTION_EXCLUSIVE_EXIT_GROUP = ("shutdown", "close_software", "run_other")


class OptionService:
    """选项服务实现"""

    def __init__(self, task_service: TaskService, signal_bus: EditorSignals):
        self.task_service = task_service
        self.signal_bus = signal_bus
        self.current_task_id = None
        self.selection = 0
        self.form_structure: Optional[Dict[str, Any]] = {}  # 保存当前表单结构

    def select_task(self, task_id: str) -> bool:
        """当任务被选中时加载选项和表单结构"""
        task = self.task_service.get_task(task_id)
        if task:
            self.selection += 1
            self.current_task_id = task_id
            # Migrations must not modify the live item if the write fails.
            self.task_service.ensure_speedrun_config_for_task(deepcopy(task), persist=True)
            if task.item_id == _PRETASK_:
                self.form_structure = self._forms().pretasks()
            elif task.item_id == _RESOURCE_: 
                self.form_structure = {"type": "resource"}
            elif task.item_id == _CONTROLLER_:
                self.form_structure = {"type": "controller"}
            elif task.item_id == POST_ACTION:
                self.form_structure = {"type": "post_action"}
            else:
                # 获取表单结构
                self.form_structure = self.get_form_structure_by_task_name(
                    task.name, self.task_service.interface
                )
            self.signal_bus.options_loaded.emit()
            return True
        return False

    def clear_selection(self) -> None:
        """重置当前选项状态，用于配置切换等场景。"""
        self.current_task_id = None
        self.selection += 1
        self.form_structure = {}

    def save_task_options(self, task_id: str | None, option_data: dict) -> bool:
        """Apply a sealed delta to this specific task, including a background draft."""
        if not task_id:
            return False
        task = deepcopy(self.task_service.get_task(task_id))
        if not task:
            return False
        if task.item_id == _PRETASK_:
            return self._on_pretask_option_updated(task, option_data)
        if task.is_base_task():
            return False
        task.task_option = merge_option_edits(task.task_option, option_data)
        if not self.task_service.update_task(task):
            return False
        self.signal_bus.task_updated.emit(self.task_service.get_task(task_id))
        # The list receives the addressed task above. Option values can be sensitive.
        self.signal_bus.option_updated.emit({})
        return True

    def _forms(self, interface=None):
        return OptionForms(
            self.task_service.interface if interface is None else interface,
            self.get_current_controller_name(), self.get_current_resource_name(),
        )

    def scoped_form(self, area: str) -> dict:
        return self._forms().scoped(area)

    def pretask_form(self):
        return {
            key: field
            for entry in self._forms().pretasks()["entries"]
            for key, field in entry["options"].items()
        }

    @staticmethod
    def pretask_values(options):
        return {
            f"entry_{index}_{name}": value
            for index, entry in enumerate(options.get("pretask_entries", []))
            if isinstance(entry, dict) and isinstance(entry.get("options"), dict)
            for name, value in entry["options"].items()
        }

    def get_setting_form_structure(self) -> dict:
        return self._forms().settings()

    def _interface_options(self) -> Dict[str, Any]:
        interface = self.task_service.interface or {}
        options = interface.get("option", {})
        return options if isinstance(options, dict) else {}

    def reveal_options(self, options: Any) -> Any:
        """解密选项树中的密码字段，供 View 展示。"""
        from app.core.utils.option_secret import decrypt_option_tree

        return decrypt_option_tree(options, self._interface_options())

    def seal_options(self, options: Any) -> Any:
        """加密选项树中的密码字段，供持久化。"""
        from app.core.utils.option_secret import encrypt_option_tree

        return encrypt_option_tree(options, self._interface_options())

    def get_options(self) -> Dict[str, Any]:
        """获取当前任务的选项（密码字段已解密）。"""
        task = self.task_service.get_task(self.current_task_id) if self.current_task_id else None
        revealed = self.reveal_options(task.task_option if task else {})
        return revealed if isinstance(revealed, dict) else {}

    def get_option(self, option_key: str) -> Any:
        """获取特定选项（密码字段已解密）。"""
        return self.get_options().get(option_key)

    def update_option(self, option_key: str, option_value: Any) -> bool:
        """更新选项"""
        sealed = self.seal_options({option_key: option_value})
        if not isinstance(sealed, dict):
            sealed = {option_key: option_value}
        return self.save_task_options(self.current_task_id, sealed)

    def update_options(self, options: Dict[str, Any]) -> bool:
        """批量更新选项"""
        sealed = self.seal_options(options)
        if not isinstance(sealed, dict):
            sealed = options
        return self.save_task_options(self.current_task_id, sealed)

    @staticmethod
    def _normalize_json_value(value: Any) -> Any:
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, dict):
            return {
                str(key): OptionService._normalize_json_value(item)
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [OptionService._normalize_json_value(item) for item in value]
        return value

    def _controller_names(self) -> set[str]:
        interface = self.task_service.interface or {}
        controllers = interface.get("controller", [])
        if not isinstance(controllers, list):
            return set()
        return {
            str(controller.get("name"))
            for controller in controllers
            if isinstance(controller, dict) and controller.get("name")
        }

    def _sanitize_controller_options(
        self,
        existing: Dict[str, Any],
        changes: Dict[str, Any],
    ) -> tuple[Dict[str, Any], Dict[str, Any]]:
        allowed_fields = _CONTROLLER_BASE_FIELDS | self._controller_names()
        sanitized = {
            key: self._normalize_json_value(value)
            for key, value in existing.items()
            if key in allowed_fields
        }
        accepted_changes = {
            key: self._normalize_json_value(value)
            for key, value in changes.items()
            if key in allowed_fields
        }
        sanitized.update(accepted_changes)
        sanitized.pop("_speedrun_config", None)
        return sanitized, accepted_changes

    def update_controller_options(self, options: Dict[str, Any]) -> bool:
        """过滤并保存 Controller 任务选项，一次写入对应一次域事件。"""
        task = deepcopy(self.task_service.get_task(_CONTROLLER_))
        if not task or not isinstance(options, dict):
            return False

        existing = task.task_option if isinstance(task.task_option, dict) else {}
        sanitized, accepted_changes = self._sanitize_controller_options(
            existing,
            options,
        )
        if "controller_options" in accepted_changes:
            sanitized["controller_options"] = self.seal_options(accepted_changes["controller_options"])
        if sanitized == existing:
            return True

        task.task_option = sanitized
        if not self.task_service.update_task(task):
            return False

        if "controller_type" in accepted_changes:
            self.task_service.refresh_hidden_flags()
            self._refresh_current_task_form_structure()
        self.signal_bus.option_updated.emit(mask_option_tree(accepted_changes, self._interface_options()))
        return True

    def update_controller_field(
        self,
        controller_name: str,
        controller_type: str,
        field_name: str,
        value: Any,
    ) -> bool:
        """将控制器表单字段转换为存储字段并保存。"""
        if not controller_name or not field_name:
            return False
        task = self.task_service.get_task(_CONTROLLER_)
        if not task:
            return False

        options = task.task_option if isinstance(task.task_option, dict) else {}
        stored = options.get(controller_name, {})
        controller_options = dict(stored) if isinstance(stored, dict) else {}

        normalized_value = self._normalize_json_value(value)
        if field_name == "config" and isinstance(normalized_value, str):
            try:
                normalized_value = jsonc.loads(normalized_value)
            except (jsonc.JSONDecodeError, ValueError):
                pass

        target_field = ALIASES.get(field_name, field_name)
        if target_field == "wait_time":
            try:
                normalized_value = max(0, int(str(normalized_value).strip() or "0"))
            except (TypeError, ValueError):
                normalized_value = 0

        controller_options[target_field] = normalized_value
        if controller_type.lower() == "playcover":
            controller_options.pop("playcover_uuid", None)
        return self.update_controller_options(
            {controller_name: controller_options}
        )

    def update_controller_device(
        self,
        controller_name: str,
        device_name: str,
        device_info: Dict[str, Any],
    ) -> bool:
        """合并设备搜索结果并保存当前控制器配置。"""
        if not controller_name or not isinstance(device_info, dict):
            return False
        task = self.task_service.get_task(_CONTROLLER_)
        if not task:
            return False
        options = task.task_option if isinstance(task.task_option, dict) else {}
        stored = options.get(controller_name, {})
        controller_options = dict(stored) if isinstance(stored, dict) else {}
        controller_options.update(self._normalize_json_value(device_info))
        controller_options["device_name"] = str(device_name or "")
        return self.update_controller_options(
            {controller_name: controller_options}
        )

    def update_controller_selection(
        self,
        controller_name: str,
        controller_info: Dict[str, Any],
    ) -> bool:
        """保存控制器类型及其接口元信息与类型默认字段。"""
        if not controller_name or not isinstance(controller_info, dict):
            return False
        task = deepcopy(self.task_service.get_task(_CONTROLLER_))
        if not task:
            return False
        options = task.task_option if isinstance(task.task_option, dict) else {}
        stored = options.get(controller_name, {})
        controller_options = dict(stored) if isinstance(stored, dict) else {}

        for key in (
            "permission_required",
            "display_short_side",
            "display_long_side",
            "display_raw",
        ):
            if controller_info.get(key) is not None:
                controller_options[key] = deepcopy(controller_info[key])

        profile = profile_for({**controller_info, "name": controller_name})
        controller_options = {**profile.defaults, **controller_options}
        if profile.kind == "playcover":
            controller_options.pop("playcover_uuid", None)

        controller_options_payload, accepted_changes = (
            self._sanitize_controller_options(
                options,
                {
                    "controller_type": controller_name,
                    controller_name: controller_options,
                },
            )
        )
        controller_changed = controller_options_payload != options
        task.task_option = controller_options_payload

        resource_task = deepcopy(self.task_service.get_task(_RESOURCE_))
        resource_changed = False
        selected_resource = ""
        if resource_task:
            resource_source = (
                resource_task.task_option
                if isinstance(resource_task.task_option, dict)
                else {}
            )
            selected_resource = selection_name(resource_source.get("resource"))
            compatible_resources: list[str] = []
            interface = self.task_service.interface or {}
            for resource in interface.get("resource", []):
                if not isinstance(resource, dict) or not resource.get("name"):
                    continue
                if is_applicable(resource, controller_name, ""):
                    compatible_resources.append(str(resource["name"]))
            if compatible_resources and selected_resource not in compatible_resources:
                selected_resource = compatible_resources[0]
                resource_task.task_option = self._normalize_resource_task_options(
                    resource_source,
                    selected_resource,
                )
                resource_changed = resource_task.task_option != resource_source

        if not controller_changed and not resource_changed:
            return True
        if resource_changed and resource_task:
            success = self.task_service.update_tasks([task, resource_task])
        else:
            success = self.task_service.update_task(task)
        if not success:
            return False

        self.selection += 1
        self.task_service.refresh_hidden_flags()
        self._refresh_current_task_form_structure()
        event_payload = dict(accepted_changes)
        if resource_changed:
            event_payload["resource"] = selected_resource
        self.signal_bus.option_updated.emit(event_payload)
        return True

    @staticmethod
    def normalize_post_action(action: Dict[str, Any] | None) -> Dict[str, Any]:
        """规范化完成后动作字段及互斥关系。"""
        normalized = dict(_POST_ACTION_DEFAULTS)
        if isinstance(action, dict):
            normalized.update(
                {
                    key: deepcopy(value)
                    for key, value in action.items()
                    if key in _POST_ACTION_KEYS
                }
            )

        selected_exit = next(
            (
                key
                for key in _POST_ACTION_EXCLUSIVE_EXIT_GROUP
                if bool(normalized.get(key))
            ),
            None,
        )
        for key in _POST_ACTION_EXCLUSIVE_EXIT_GROUP:
            normalized[key] = key == selected_exit

        action_keys = {
            "shutdown",
            "close_controller",
            "close_software",
            "run_other",
            "run_program",
        }
        if normalized.get("none"):
            for key in action_keys:
                normalized[key] = False
        elif not any(bool(normalized.get(key)) for key in action_keys):
            normalized["none"] = True
        else:
            normalized["none"] = False

        if not normalized.get("run_other"):
            normalized["target_config"] = ""
        return normalized

    def change_post_action(self, field: str, value: object) -> bool:
        task = self.task_service.get_task(POST_ACTION)
        if not task or field not in _POST_ACTION_KEYS:
            return False
        action = self.normalize_post_action(task.task_option.get("post_action"))
        if field in ("program_path", "program_args"):
            if not isinstance(value, str):
                return False
        elif field == "target_config":
            if (
                not action["run_other"]
                or not isinstance(value, str)
                or not self.task_service.config_service.get_config(value)
            ):
                return False
        elif not isinstance(value, bool):
            return False
        elif field not in ("none", "always_run") and value:
            action["none"] = False
            if field in _POST_ACTION_EXCLUSIVE_EXIT_GROUP:
                for other in _POST_ACTION_EXCLUSIVE_EXIT_GROUP:
                    action[other] = other == field
                if field == "run_other" and not action["target_config"]:
                    choices = self.task_service.config_service.list_configs()
                    action["target_config"] = next((v["item_id"] for v in choices), "")
        action[field] = value
        return self.update_post_action(action)

    def update_post_action(self, action: Dict[str, Any]) -> bool:
        """规范化并保存 Post-Action，一次写入对应一次域事件。"""
        task = deepcopy(self.task_service.get_task(POST_ACTION))
        if not task:
            return False

        normalized = self.normalize_post_action(action)
        new_options = {"post_action": normalized}
        existing = task.task_option if isinstance(task.task_option, dict) else {}
        if existing == new_options:
            return True

        task.task_option = new_options
        if not self.task_service.update_task(task):
            return False
        self.signal_bus.option_updated.emit({"post_action": normalized})
        return True

    def get_current_speedrun_config(self) -> Dict[str, Any]:
        """返回当前普通任务的标准化条件执行配置。"""
        if not self.current_task_id:
            return {}
        task = self.task_service.get_task(self.current_task_id)
        if not task or task.is_base_task() or task.is_builtin_task():
            return {}
        existing = (
            task.task_option.get("_speedrun_config")
            if isinstance(task.task_option, dict)
            else None
        )
        return self.task_service.build_speedrun_config(task.name, existing)

    def get_current_run_rule_state(self) -> Dict[str, Any]:
        """返回当前普通任务的运行规则成功记录（只读）。"""
        if not self.current_task_id:
            return default_state()
        task = self.task_service.get_task(self.current_task_id)
        if not task or task.is_base_task() or task.is_builtin_task():
            return default_state()
        # Runner 使用独立快照，成功记录可能比任务列表缓存更新。
        config = self.task_service.config_service.get_current_config()
        saved = next((t for t in config.tasks if t.item_id == task.item_id), None)
        if not saved or not isinstance(saved.task_option, dict):
            return default_state()
        return normalize_state(saved.task_option.get(STATE_KEY))

    def update_speedrun_config(self, config: dict, *, task_id: str | None = None) -> bool:
        task_id = task_id or self.current_task_id
        if not task_id:
            return False
        task = self.task_service.get_task(task_id)
        if not task or task.is_base_task() or task.is_builtin_task() or task.is_hidden:
            return False
        normalized = self.task_service.build_speedrun_config(task.name, config)
        return self.save_task_options(task.item_id, {"_speedrun_config": normalized})

    def save_expression(self, task_id, expression):
        from app.core.run_rule import cron_problem

        task = self.task_service.get_task(task_id)
        if not task or not isinstance(expression, str) or cron_problem(expression) == "invalid_cron":
            return False
        cfg = self.task_service.build_speedrun_config(task.name, task.task_option.get("_speedrun_config"))
        cfg["rule"]["expression"] = expression
        return self.update_speedrun_config(cfg, task_id=task_id)

    def update_setting_options(self, options: Dict[str, Any]) -> bool:
        """保存 Setting 表单值，存储位置由 ConfigService 统一管理。"""
        sealed = self.seal_options(options)
        if not isinstance(sealed, dict):
            sealed = options
        saved = self.task_service.config_service.update_current_setting_options(sealed)
        if not saved:
            return False
        self.task_service.publish_config(saved)
        self.signal_bus.option_updated.emit(mask_option_tree(sealed, self._interface_options()))
        return True

    def _resource_option_names(self, resource_name: str) -> tuple[set[str], set[str]]:
        all_names: set[str] = set()
        active_names: set[str] = set()
        interface = self.task_service.interface or {}
        resources = interface.get("resource", [])
        if not isinstance(resources, list):
            return all_names, active_names
        for resource in resources:
            if not isinstance(resource, dict):
                continue
            names = resource.get("option", [])
            if not isinstance(names, list):
                continue
            valid_names = {name for name in names if isinstance(name, str)}
            all_names.update(valid_names)
            if resource.get("name") == resource_name:
                active_names = valid_names
        return all_names, active_names

    def _normalize_resource_task_options(
        self,
        source: Dict[str, Any],
        resource_name: str,
        submitted_options: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        all_names, active_names = self._resource_option_names(resource_name)
        stored = source.get("resource_options", {})
        stored_options = dict(stored) if isinstance(stored, dict) else {}

        for name in all_names:
            if name in source and name not in stored_options:
                stored_options[name] = deepcopy(source[name])
        if isinstance(submitted_options, dict):
            stored_options = merge_option_edits(
                stored_options, {
                    key: deepcopy(value)
                    for key, value in submitted_options.items()
                    if key in active_names
                }
            )

        for name in all_names:
            if name not in stored_options:
                continue
            value = stored_options[name]
            if name not in active_names:
                stored_options[name] = (
                    {**value, "hidden": True}
                    if isinstance(value, dict)
                    else {"value": value, "hidden": True}
                )
            elif isinstance(value, dict) and "hidden" in value:
                visible_value = {
                    key: item for key, item in value.items() if key != "hidden"
                }
                stored_options[name] = (
                    visible_value["value"]
                    if set(visible_value) == {"value"}
                    else visible_value
                )

        normalized: Dict[str, Any] = {"resource": resource_name}
        setting_options = source.get("setting_options")
        if isinstance(setting_options, dict):
            normalized["setting_options"] = deepcopy(setting_options)
        if stored_options:
            normalized["resource_options"] = stored_options
        return normalized

    def compatible_resources(self):
        name = self.get_current_controller_name()
        return [
            entry for entry in self.task_service.interface.get("resource", [])
            if isinstance(entry, dict) and entry.get("name") and is_applicable(entry, name, "")
        ]

    def update_resource_selection(self, resource_name: str) -> bool:
        """更新 Resource 基础任务，并在持久化成功后通知资源上下文变化。"""
        resource_task = deepcopy(self.task_service.get_task(_RESOURCE_))
        if not resource_task:
            return False
        existing = (
            resource_task.task_option
            if isinstance(resource_task.task_option, dict)
            else {}
        )
        resource_task.task_option = self._normalize_resource_task_options(
            existing,
            resource_name,
        )
        if resource_task.task_option == existing:
            return True

        if not self.task_service.update_task(resource_task):
            return False

        self.selection += 1
        self.task_service.refresh_hidden_flags()
        self._refresh_current_task_form_structure()
        self.signal_bus.option_updated.emit({"resource": resource_name})
        return True

    def update_resource_options(
        self,
        resource_options: Dict[str, Any],
        active_option_names: List[str],
    ) -> bool:
        """保存当前资源的子选项，并维护其他资源选项的 hidden 状态。"""
        resource_task = deepcopy(self.task_service.get_task(_RESOURCE_))
        if not resource_task:
            return False
        existing = (
            resource_task.task_option
            if isinstance(resource_task.task_option, dict)
            else {}
        )
        resource_name = selection_name(existing.get("resource"))
        sealed_resource_options = self.seal_options(resource_options)
        if not isinstance(sealed_resource_options, dict):
            sealed_resource_options = resource_options
        resource_task.task_option = self._normalize_resource_task_options(
            existing,
            resource_name,
            {
                key: value
                for key, value in sealed_resource_options.items()
                if key in set(active_option_names)
            },
        )

        if not self.task_service.update_task(resource_task):
            return False

        self.signal_bus.option_updated.emit(mask_option_tree(sealed_resource_options, self._interface_options()))
        return True

    def get_form_structure(self) -> Optional[Dict[str, Any]]:
        """获取当前表单结构"""
        return self.form_structure

    def process_option_def(self, option_def: dict, all_options: dict, option_key: str = "") -> dict:
        return self._forms({"option": all_options}).field(option_key, option_def)

    def get_current_controller_name(self) -> str:
        """当前选中的控制器 name（interface.controller[].name）。"""
        controller_task = self.task_service.get_task(_CONTROLLER_)
        if controller_task and isinstance(controller_task.task_option, dict):
            return selection_name(controller_task.task_option.get("controller_type"))
        return ""

    def get_current_resource_name(self) -> str:
        """当前选中的资源 name（interface.resource[].name）。"""
        resource_task = self.task_service.get_task(_RESOURCE_)
        if resource_task and isinstance(resource_task.task_option, dict):
            return selection_name(resource_task.task_option.get("resource"))
        return ""

    def get_visible_unread_options(self, task_id: str) -> list[str]:
        """保留受资源或控制器限制的未读提醒，等对应选项可查看时再显示。"""
        task = self.task_service.get_task(task_id)
        if not task or not task.unread_options:
            return []
        return self.task_service.visible_unread_options(task)

    def _refresh_current_task_form_structure(self) -> None:
        """资源/控制器变化后，为当前选中的普通任务重算表单结构并通知 UI。"""
        if not self.current_task_id:
            return
        task = self.task_service.get_task(self.current_task_id)
        if not task or task.is_base_task():
            return
        interface = getattr(self.task_service, "interface", None)
        if not interface:
            return
        self.form_structure = (
            self.get_form_structure_by_task_name(task.name, interface) or {}
        )
        self.signal_bus.options_loaded.emit()

    def get_form_structure_by_task_name(self, task_name: str, interface: dict) -> dict | None:
        return self._forms(interface).task(task_name)

    def set_pretask_enabled(self, index: int, enabled: bool) -> bool:
        if not isinstance(enabled, bool) or not any(
            item["index"] == index for item in self._forms().pretasks()["entries"]
        ):
            return False
        task = deepcopy(self.task_service.get_task(_PRETASK_))
        if not task:
            return False
        pretask_entry(task.task_option, index)["enabled"] = enabled
        if not self.task_service.update_task(task):
            return False
        self.signal_bus.option_updated.emit({})
        return True

    def _on_pretask_option_updated(self, task: TaskItem, option_data: dict) -> bool:
        """Widget keys retain the original index, including gaps from filtering."""
        schema = self.pretask_form()
        if not option_data or any(key not in schema for key in option_data):
            return False
        for key, value in option_data.items():
            _, index, name = key.split("_", 2)
            entry = pretask_entry(task.task_option, int(index))
            patch = self.seal_options({name: value})
            entry["options"] = merge_option_edits(entry.get("options", {}), patch)
        for key in ("_speedrun_config", STATE_KEY, "_speedrun_state"):
            task.task_option.pop(key, None)
        if not self.task_service.update_task(task):
            return False
        self.signal_bus.option_updated.emit({})
        return True
