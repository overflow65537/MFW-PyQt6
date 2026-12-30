"""Normalize legacy data in memory once the target Interface is known."""

from typing import Any, Dict, List

from app.common.constants import (
    _PRETASK_,
    _CONTROLLER_,
    _RESOURCE_,
    _SETTING_,
    POST_ACTION,
)
from app.core.item import ConfigItem, TaskItem


class ConfigDefaults:
    @staticmethod
    def _get_first_interface_name(interface: dict, key: str) -> str:
        items = interface.get(key, [])
        if isinstance(items, list) and items and isinstance(items[0], dict):
            return str(items[0].get("name", "") or "")
        return ""

    @staticmethod
    def _make_base_task(
        item_id: str, task_option: Dict[str, Any] | None = None
    ) -> TaskItem:
        names = {
            _PRETASK_: "PreTask",
            _CONTROLLER_: "Controller",
            _RESOURCE_: "Resource",
            POST_ACTION: "Post-Action",
        }
        return TaskItem(
            name=names.get(item_id, item_id),
            item_id=item_id,
            is_checked=True,
            task_option=dict(task_option or {}),
        )

    @classmethod
    def _ensure_base_task_order(cls, config: ConfigItem, interface: dict) -> bool:
        """Ensure PreTask, Controller, Resource prefix and Post-Action suffix."""
        if not config or not isinstance(config.tasks, list):
            return False
        changed = False
        first_by_id: Dict[str, TaskItem] = {}
        normal_tasks: List[TaskItem] = []
        for task in config.tasks:
            if task.item_id in (_PRETASK_, _CONTROLLER_, _RESOURCE_, POST_ACTION):
                if task.item_id not in first_by_id:
                    first_by_id[task.item_id] = task
                else:
                    changed = True
            elif task.item_id == _SETTING_:
                changed = True
            else:
                normal_tasks.append(task)

        if _PRETASK_ not in first_by_id:
            first_by_id[_PRETASK_] = cls._make_base_task(_PRETASK_, {})
            changed = True
        if _CONTROLLER_ not in first_by_id:
            first_by_id[_CONTROLLER_] = cls._make_base_task(
                _CONTROLLER_,
                {
                    "controller_type": cls._get_first_interface_name(
                        interface, "controller"
                    )
                },
            )
            changed = True
        if _RESOURCE_ not in first_by_id:
            first_by_id[_RESOURCE_] = cls._make_base_task(
                _RESOURCE_,
                {"resource": cls._get_first_interface_name(interface, "resource")},
            )
            changed = True
        if POST_ACTION not in first_by_id:
            first_by_id[POST_ACTION] = cls._make_base_task(POST_ACTION, {})
            changed = True

        ordered = [
            first_by_id[_PRETASK_],
            first_by_id[_CONTROLLER_],
            first_by_id[_RESOURCE_],
            *normal_tasks,
            first_by_id[POST_ACTION],
        ]
        if [t.item_id for t in ordered] != [t.item_id for t in config.tasks]:
            changed = True
        config.tasks = ordered
        return changed

    @classmethod
    def prepare_config(cls, config: ConfigItem, interface: dict) -> bool:
        """仅在目标资源包已确定后迁移，调用方负责决定是否写回。"""
        changed = cls._migrate_global_options_storage(config, interface)
        return cls._ensure_base_task_order(config, interface) or changed

    @classmethod
    def _migrate_global_options_storage(
        cls, config: ConfigItem, interface: dict
    ) -> bool:
        """将历史全局选项迁移到 Resource.task_option.setting_options。"""
        changed = False
        resource_task = next(
            (task for task in config.tasks if task.item_id == _RESOURCE_), None
        )
        if resource_task is None:
            resource_task = cls._make_base_task(
                _RESOURCE_,
                {
                    "resource": cls._get_first_interface_name(interface, "resource"),
                    "setting_options": {},
                },
            )
            controller_index = next(
                (
                    idx
                    for idx, task in enumerate(config.tasks)
                    if task.item_id == _CONTROLLER_
                ),
                -1,
            )
            if controller_index >= 0:
                config.tasks.insert(controller_index + 1, resource_task)
            else:
                config.tasks.insert(0, resource_task)
            changed = True
        if not isinstance(resource_task.task_option, dict):
            resource_task.task_option = {}
            changed = True

        setting_options: Dict[str, Any] = {}
        existing = resource_task.task_option.get("setting_options")
        if isinstance(existing, dict):
            setting_options.update(existing)

        legacy_root = getattr(config, "global_options", {})
        if isinstance(legacy_root, dict):
            for key, value in legacy_root.items():
                if key not in setting_options:
                    setting_options[key] = value
                    changed = True
            if legacy_root:
                config.global_options = {}
                changed = True

        task_option = resource_task.task_option
        legacy_nested = task_option.get("global_options")
        if isinstance(legacy_nested, dict):
            for key, value in legacy_nested.items():
                if key not in setting_options:
                    setting_options[key] = value
                    changed = True
            task_option.pop("global_options", None)
            changed = True

        # 读取历史 Setting 基础任务的选项
        legacy_setting_task = next(
            (task for task in config.tasks if task.item_id == _SETTING_), None
        )
        if legacy_setting_task is not None and isinstance(
            legacy_setting_task.task_option, dict
        ):
            for key, value in legacy_setting_task.task_option.items():
                if key not in setting_options:
                    setting_options[key] = value
                    changed = True

        # 已加载 interface 中 global_option 已转为 setting；收集 setting 引用的 option key，迁移旧扁平值。
        setting_option_names: set[str] = set()
        for section in interface.get("setting", []):
            if not isinstance(section, dict):
                continue
            for name in (
                section.get("option", [])
                if isinstance(section.get("option"), list)
                else []
            ):
                if isinstance(name, str) and name:
                    setting_option_names.add(name)
        for option_name in list(setting_option_names):
            if option_name in task_option:
                if option_name not in setting_options:
                    setting_options[option_name] = task_option[option_name]
                task_option.pop(option_name, None)
                changed = True

        if task_option.get("setting_options") != setting_options:
            task_option["setting_options"] = setting_options
            changed = True

        return changed
