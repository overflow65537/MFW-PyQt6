from collections import defaultdict, deque
from copy import deepcopy
from typing import Any, Dict, List, Optional

from app.common.constants import _CONTROLLER_, _PRETASK_, _RESOURCE_, POST_ACTION
from app.core.builtin_i18n_defaults import DEFAULT_BUILTIN_TRANSLATIONS
from app.core.builtin_task_loader import (
    TASK_SOURCE_BUILTIN,
    BuiltinTaskLoader,
    build_effective_interface,
)
from app.core.config.repository import merge_edits
from app.core.item import ConfigItem, TaskItem
from app.core.model import CoreError, RunMode
from app.core.plan import build_plan, refresh_visibility, rule_config
from app.core.run_rule import (
    LEGACY_STATE_KEY,
    STATE_KEY,
    default_run_rule_config,
    migrate_task_state,
    normalize_run_rule_config,
)
from app.core.service.i18n_service import I18nService
from app.core.utils.active_options import OptionResolver, selection_name
from app.core.utils.option_presets import apply_pretask_preset, preset_options
from app.core.utils.option_secret import encrypt_option_tree, password_field_names
from app.core.utils.task_options import (
    build_option_defaults,
    option_paths,
    sync_task_options,
)
from app.desktop.config_service import ConfigService
from app.desktop.contracts import EditorTarget
from app.desktop.signals import EditorSignals
from app.utils.logger import logger


class TaskService:
    """任务服务实现"""

    def __init__(
        self,
        config_service: ConfigService,
        signal_bus: EditorSignals,
        interface: Dict[str, Any],
        *,
        config_id: str | None = None,
        document=None,
    ):
        self.document = document
        self.config_service = config_service
        self.signal_bus = signal_bus
        self.current_tasks = []
        self._controller_original = {}
        self.know_task = []
        self.resource_interface = interface or {}
        self.builtin_i18n_service = I18nService(language=self._detect_interface_language())
        self._refresh_builtin_i18n()
        self.builtin_task_loader = BuiltinTaskLoader(
            i18n_service=self.builtin_i18n_service
        )
        self.interface = self.build_effective_interface(
            self.resource_interface, self.builtin_task_loader
        )
        self.default_option = self.gen_default_option()
        target = config_id if config_id is not None else self.config_service.current_config_id
        if target and not self.on_config_changed(target):
            raise OSError("Could not prepare task configuration")

    build_effective_interface = staticmethod(build_effective_interface)

    def _resolve_interface_dir(self):
        from app.desktop.interface_manager import InterfaceManager

        manager = self.document or InterfaceManager()
        return getattr(manager, "_interface_dir", None)

    def _detect_interface_language(self) -> str:
        from app.desktop.interface_manager import InterfaceManager

        manager = self.document or InterfaceManager()
        return getattr(manager, "_current_language", "zh_cn")

    def _refresh_builtin_i18n(self) -> None:
        language = self._detect_interface_language()
        self.builtin_i18n_service.language = language
        default_mapping = DEFAULT_BUILTIN_TRANSLATIONS.get(language, {})
        self.builtin_i18n_service.set_translations(language, default_mapping)
        interface_dir = self._resolve_interface_dir()
        if interface_dir:
            self.builtin_i18n_service.load_translations_from_interface(
                self.resource_interface, interface_dir
            )

    def rebuild_builtin_extensions(self) -> None:
        """在语言、bundle 或运行态 interface 变化后重建内置任务扩展。"""
        self._refresh_builtin_i18n()
        self.builtin_task_loader.reload()
        self.interface = self.build_effective_interface(
            self.resource_interface, self.builtin_task_loader
        )
        self.default_option = self.gen_default_option()

    def update_runtime_interface(self, interface: Dict[str, Any]) -> None:
        """更新运行期 interface，同时保留 Core 外部加载的内置任务描述。"""
        self.resource_interface = interface or {}
        self.rebuild_builtin_extensions()

    def on_config_changed(self, config_id: str):
        """一次加载中完成旧配置迁移、选项补全和首次任务初始化。"""
        if not config_id:
            return
        config = self.config_service.get_config(config_id)
        if not config:
            return
        return self.load_config(config)

    def load_config(self, config: ConfigItem) -> bool:
        config = self.config_service.repo.assign_task_ids(config)
        return self.install_config(config, self.prepare_tasks(config))

    def prepare_tasks(self, config: ConfigItem) -> bool:
        """Migrate an isolated snapshot without writing it or publishing any events."""
        changed = ConfigService.prepare_config(config, self.interface)
        changed = sync_task_options(config.tasks, self.interface, self.default_option) or changed
        if not config.interface_task_list_materialized:
            self._append_default_tasks(config, self.interface)
            changed = True
        # Older clients may have saved cleartext before a field became a password.
        # Do this on the editor's own document, never when compiling a preview.
        definitions = self.interface.get("option", {})
        if any(password_field_names(spec) for spec in definitions.values()):
            for task in config.tasks:
                sealed = encrypt_option_tree(task.task_option, definitions)
                if sealed != task.task_option:
                    task.task_option = sealed
                    changed = True
        return changed

    def install_config(self, config: ConfigItem, changed: bool) -> bool:
        if changed and not self.config_service.update_config(config.item_id, config):
            logger.warning("保存任务配置失败: %s", config.item_id)
            return False
        self.publish_config(config)
        return True

    def publish_config(self, config: ConfigItem) -> None:
        self._set_current_tasks(config.tasks)
        self.know_task = config.know_task

    def _append_default_tasks(self, config: ConfigItem, interface: dict) -> None:
        """保留旧配置中已经存在或用户主动移除的任务，按声明顺序一次插入。"""
        known = dict.fromkeys(
            name for name in config.know_task or [] if isinstance(name, str) and name
        )
        existing = {task.name for task in config.tasks if not task.is_base_task()}
        additions = []
        for definition in interface.get("task", []):
            if not isinstance(definition, dict) or definition.get("builtin"):
                continue
            name = definition.get("name")
            if not isinstance(name, str) or not name or name in known:
                continue
            known[name] = None
            if name in existing:
                continue
            additions.append(TaskItem(
                name=name,
                item_id=TaskItem.generate_id(),
                is_checked=bool(definition.get("default_check", False)),
                task_option=self.gen_single_task_default_option(definition, interface),
            ))
        # prepare_config 已确保最后一项为 Post-Action。
        config.tasks[-1:-1] = additions
        config.know_task = list(known)
        config.interface_task_list_materialized = True

    def build_initial_tasks(
        self,
        config: ConfigItem,
        interface: dict,
        preset: dict | None = None,
        shared_tasks: list | None = None,
    ) -> None:
        """在内存中构造目标配置，创建成功后才切换当前配置。"""
        from app.utils.config_share import shareable_options

        ConfigService.prepare_config(config, interface)
        config.tasks = [t for t in config.tasks if t.is_base_task()]
        config.know_task = []
        if shared_tasks is None and preset is None:
            self._append_default_tasks(config, interface)
            return

        if shared_tasks is None:
            apply_pretask_preset(config.tasks[0].task_option, preset or {}, interface)
        elif not any(t.get("builtin") for t in interface.get("task", ())):
            interface = self.build_effective_interface(interface, self.builtin_task_loader)

        definitions = {
            t["name"]: t for t in interface.get("task", [])
            if isinstance(t, dict) and t.get("name")
        }
        shared = shared_tasks is not None
        entries = shared_tasks if shared else (preset or {}).get("task", [])
        if not isinstance(entries, list):
            raise ValueError("任务列表必须为数组")
        additions = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            raw_name = entry.get("name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                continue
            name = raw_name.strip()
            definition = definitions.get(name)
            source = (entry.get("task_source") or "resource") if shared else "resource"
            builtin_key = (entry.get("builtin_key") or "") if shared else ""
            if source == TASK_SOURCE_BUILTIN:
                builtin = self.builtin_task_loader.get_by_key(builtin_key)
                if not builtin or builtin.name != name:
                    logger.warning("跳过未知内置任务: %s", builtin_key)
                    continue
            elif not definition:
                logger.warning("跳过资源包中不存在的任务: %s", name)
                continue
            if shared:
                raw = entry.get("task_option")
                values = shareable_options(
                    raw, interface=interface, task_name=name
                ) if isinstance(raw, dict) else {}
            else:
                assert definition is not None  # Presets only contain resource tasks.
                values = self.gen_single_task_default_option(definition, interface)
                overrides = entry.get("option")
                if isinstance(overrides, dict):
                    values = preset_options(
                        definition, values, overrides, interface.get("option", {})
                    )
            task = TaskItem(
                name=name,
                item_id=TaskItem.generate_id(),
                is_checked=bool(entry.get("is_checked" if shared else "enabled", True)),
                task_option=values,
                task_source=source,
                builtin_key=builtin_key,
            )
            additions.append(task)
        if shared_tasks is not None:
            sync_task_options(additions, interface)
        config.tasks[-1:-1] = additions
        config.know_task = [t.name for t in additions]
        config.interface_task_list_materialized = True

    def _initialize_current(
        self, preset: dict | None = None, shared_tasks: list | None = None
    ) -> bool:
        config = self.config_service.get_current_config()
        self.build_initial_tasks(config, self.interface, preset, shared_tasks)
        if not self.config_service.update_config(config.item_id, config):
            return False
        self.publish_config(config)
        return True

    def init_new_config(self) -> bool:
        return self._initialize_current()

    def init_config_from_preset(self, preset: Dict[str, Any]) -> bool:
        if not isinstance(preset, dict) or not preset or not isinstance(preset.get("task", []), list):
            return False
        return self._initialize_current(preset=preset)

    def init_config_from_shared(self, shared_tasks: List[Dict[str, Any]]) -> bool:
        if not isinstance(shared_tasks, list):
            return False
        return self._initialize_current(shared_tasks=shared_tasks)

    def apply_preset(self, preset: dict) -> bool:
        """Keep existing row identities, matching repeated names in occurrence order."""
        if not isinstance(preset, dict) or not preset or not isinstance(preset.get("task", []), list):
            return False
        config_id = self.config_service.current_config_id
        config = self.config_service.get_config(config_id) if config_id else None
        if not config:
            return False

        existing = defaultdict(deque)
        for task in config.tasks:
            if task.item_id == _PRETASK_:
                apply_pretask_preset(task.task_option, preset, self.interface)
            elif not task.is_base_task():
                task.is_checked = False
                existing[task.name].append(task)

        definitions = {task["name"]: task for task in self.interface.get("task", [])}
        additions = []
        for row in preset.get("task", []):
            if not isinstance(row, dict) or not isinstance(row.get("name"), str):
                continue
            name = row["name"].strip()
            definition = definitions.get(name)
            if not definition:
                continue
            if existing[name]:
                task = existing[name].popleft()
            else:
                task = TaskItem(
                    name=name,
                    item_id=TaskItem.generate_id(),
                    is_checked=True,
                    task_option=self.gen_single_task_default_option(definition),
                )
                additions.append(task)
            task.is_checked = bool(row.get("enabled", True))
            if isinstance(row.get("option"), dict):
                task.task_option = preset_options(
                    definition, task.task_option, row["option"], self.interface.get("option", {})
                )

        before_post = next(
            (i for i, task in enumerate(config.tasks) if task.item_id == POST_ACTION),
            len(config.tasks),
        )
        config.tasks[before_post:before_post] = additions
        if not self.config_service.update_config(config_id, config):
            return False
        self.publish_config(config)
        return True

    def reload_interface(self, interface: Dict[str, Any]):
        """刷新 interface 数据，用于热更新后同步"""
        logger.info("重新加载 interface 数据...")
        if not interface:
            raise ValueError("Interface not loaded")
        self.resource_interface = interface
        self.rebuild_builtin_extensions()
        # 切换 bundle 时 current_tasks 可能仍属于上一份配置，必须按目标 ID 重新读取。
        self.on_config_changed(self.config_service.current_config_id)

        logger.info("interface 数据重新加载完成")

    def _set_current_tasks(self, tasks: list[TaskItem]) -> None:
        """所有从持久层替换的任务都需重新计算非持久化的可见性。"""
        self.current_tasks = tasks
        controller = self.get_task(_CONTROLLER_)
        self._controller_original = deepcopy(controller.task_option) if controller else {}
        self.refresh_hidden_flags()

    def refresh_hidden_flags(
        self, tasks: list[TaskItem] | None = None, interface: dict | None = None
    ) -> None:
        refresh_visibility(
            self.current_tasks if tasks is None else tasks,
            getattr(self, "interface", {}) if interface is None else interface,
        )

    def _get_interface_speedrun(self, task_name: str) -> Dict[str, Any]:
        """从 interface 中获取任务的 speedrun 配置"""
        if not self.interface:
            return {}
        for task in self.interface.get("task", []):
            if task.get("name") == task_name:
                speedrun_cfg = task.get("speedrun")
                return deepcopy(speedrun_cfg) if isinstance(speedrun_cfg, dict) else {}
        return {}

    def build_speedrun_config(self, task_name: str, existing: dict | None = None) -> dict:
        return rule_config(self._get_interface_speedrun(task_name), existing)

    def ensure_speedrun_config_for_task(
        self, task: TaskItem, persist: bool = False
    ) -> Dict[str, Any]:
        """
        确保任务包含标准化的 speedrun 配置；可选持久化
        
        注意：基础任务（Controller, Resource, Post-Action）不需要 speedrun_config
        """
        # 基础任务不需要运行规则配置与状态
        if task.is_base_task() or task.is_builtin_task():
            if isinstance(task.task_option, dict):
                removed = False
                for key in ("_speedrun_config", STATE_KEY, LEGACY_STATE_KEY):
                    if key in task.task_option:
                        del task.task_option[key]
                        removed = True
                if removed and persist:
                    self.update_task(task)
            return {}

        if not isinstance(task.task_option, dict):
            task.task_option = {}

        existing_raw = task.task_option.get("_speedrun_config")
        normalized = self.build_speedrun_config(task.name, existing_raw)
        changed = existing_raw != normalized
        if changed:
            task.task_option["_speedrun_config"] = normalized
        state_changed = migrate_task_state(task.task_option, existing_raw)
        if (changed or state_changed) and persist:
            self.update_task(task)
        return normalized

    def add_task(self, task_name: str) -> bool:
        """添加任务

        Args:
            task_name: 任务名称
        """
        if not self.interface:
            raise ValueError("Interface not loaded")
        for task in self.interface.get("task", []):
            if task["name"] == task_name:
                # 为当前任务动态生成默认选项
                task_default_option = self.gen_single_task_default_option(task)

                # 任务是否默认选中
                default_check = False
                for task in self.interface.get("task", []):
                    if task["name"] == task_name:
                        default_check = task.get("default_check", False)
                        break

                new_task = TaskItem(
                    name=task["name"],
                    item_id=TaskItem.generate_id(),
                    is_checked=default_check,
                    task_option=task_default_option,
                )
                return self.insert_tasks(self.config_service.target, [new_task])
        return False

    def gen_single_task_default_option(
        self, task: dict, interface: dict | None = None
    ) -> dict[str, dict]:
        """使用任务自身的声明，避免为每个任务重新扫描整份 interface。"""
        interface = self.interface if interface is None else interface
        if not interface:
            raise ValueError("Interface not loaded")

        task_name = task["name"]
        task_default_option = build_option_defaults(
            task.get("option", []), interface.get("option", {})
        )
        is_base_task_name = task_name in ["Controller", "Resource", "Post-Action", "PreTask"]
        is_builtin_task = bool(task.get("builtin") or task.get("task_source") == TASK_SOURCE_BUILTIN)
        if not is_base_task_name and not is_builtin_task:
            rule = task.get("speedrun")
            task_default_option["_speedrun_config"] = (
                normalize_run_rule_config(rule) if isinstance(rule, dict) and rule
                else default_run_rule_config()
            )

        return task_default_option

    def gen_default_option(self) -> dict[str, dict[str, dict]]:
        """生成所有任务的默认选项映射"""
        if not self.interface:
            raise ValueError("Interface not loaded")

        default_option = {}

        # Iterate through all tasks
        for task in self.interface.get("task", []):
            default_option[task["name"]] = self.gen_single_task_default_option(task)

        return default_option

    def _merge_task_edit(self, saved: TaskItem, incoming: TaskItem) -> TaskItem:
        """保留由其他命令独立写入的字段。"""
        if saved.item_id == _CONTROLLER_:
            # 只写入相对上次加载发生的变化，保留 CLI 刚探测的设备字段。
            incoming.task_option = merge_edits(
                self._controller_original, incoming.task_option, saved.task_option
            )
        elif saved.item_id == _RESOURCE_:
            incoming.task_option["setting_options"] = deepcopy(
                saved.task_option.get("setting_options", {})
            )
        elif not saved.is_base_task() and not saved.is_builtin_task():
            # 运行记录由 Runner 写入，编辑表单不拥有这部分数据。
            migrate_task_state(saved.task_option, saved.task_option.get("_speedrun_config"))
            incoming.task_option.pop(LEGACY_STATE_KEY, None)
            if STATE_KEY in saved.task_option:
                incoming.task_option[STATE_KEY] = deepcopy(saved.task_option[STATE_KEY])
            else:
                incoming.task_option.pop(STATE_KEY, None)
        return incoming

    def update_task(self, task_data: TaskItem) -> bool:
        """An edit must never recreate a task removed after a form was opened."""
        config_id = self.config_service.current_config_id
        config = self.config_service.get_config(config_id)
        if not config:
            return False
        for i, task in enumerate(config.tasks):
            if task.item_id == task_data.item_id:
                config.tasks[i] = self._merge_task_edit(task, deepcopy(task_data))
                if not self.config_service.update_config(config_id, config):
                    return False
                self.publish_config(config)
                return True
        return False

    def insert_tasks(self, target: EditorTarget, tasks: list[TaskItem], after: str | None = None) -> bool:
        if not self.config_service.accepts(target) or not tasks:
            return False
        config = self.config_service.get_config(target.config_id)
        if not config:
            return False
        ids = [t.item_id for t in config.tasks]
        additions = {t.item_id for t in tasks}
        if len(additions) != len(tasks) or not all(additions) or additions.intersection(ids):
            return False
        if any(t.is_base_task() for t in tasks):
            return False
        if after is not None:
            if after not in ids or after in (_CONTROLLER_, POST_ACTION):
                return False
            offset = ids.index(after) + 1
        else:
            offset = ids.index(POST_ACTION) if POST_ACTION in ids else len(ids)
        config.tasks[offset:offset] = tasks
        config.tasks = self._normalize_task_order(config.tasks)
        if not self.config_service.update_config(target.config_id, config):
            return False
        self.publish_config(config)
        for task in config.tasks:
            if task.item_id in additions:
                self.signal_bus.task_updated.emit(task)
        return True

    def set_checked(self, target: EditorTarget, ids: list[str], checked: bool) -> bool:
        if not self.config_service.accepts(target) or not ids or len(ids) != len(set(ids)):
            return False
        config = self.config_service.get_config(target.config_id)
        if not config:
            return False
        self.refresh_hidden_flags(config.tasks)
        by_id = {t.item_id: t for t in config.tasks}
        allowed = {d.get("name") for d in self.interface.get("task", [])}
        changed = set()
        for key in ids:
            task = by_id.get(key)
            if not task or task.is_base_task() or task.is_hidden or task.name not in allowed:
                return False
            if task.is_checked != checked:
                task.is_checked = checked
                changed.add(key)
        if not changed:
            return True
        if not self.config_service.update_config(target.config_id, config):
            return False
        self._set_current_tasks(config.tasks)
        for task in config.tasks:
            if task.item_id in changed:
                self.signal_bus.task_updated.emit(task)
        return True

    def reorder_tasks(self, target: EditorTarget, previous: list[str], order: list[str]) -> bool:
        if not self.config_service.accepts(target):
            return False
        config = self.config_service.get_config(target.config_id)
        if not config or [t.item_id for t in config.tasks] != previous:
            return False
        if not order or len(order) != len(previous) or set(previous) != set(order):
            return False
        self.refresh_hidden_flags(config.tasks)
        for i, task in enumerate(config.tasks):
            if (task.is_base_task() or task.is_hidden) and order[i] != task.item_id:
                return False
        by_id = {t.item_id: t for t in config.tasks}
        config.tasks = [by_id[key] for key in order]
        if not self.config_service.update_config(target.config_id, config):
            return False
        self._set_current_tasks(config.tasks)
        return True

    def _normalize_task_order(self, tasks: list[TaskItem]) -> list[TaskItem]:
        """固定基础任务顺序：PreTask, Controller, Resource，Post-Action 置尾。"""
        base: dict[str, TaskItem] = {}
        normal: list[TaskItem] = []
        for task in tasks:
            if task.item_id in (_PRETASK_, _CONTROLLER_, _RESOURCE_, POST_ACTION):
                base.setdefault(task.item_id, task)
            else:
                normal.append(task)
        ordered: list[TaskItem] = []
        for item_id in (_PRETASK_, _CONTROLLER_, _RESOURCE_):
            if item_id in base:
                ordered.append(base[item_id])
        ordered.extend(normal)
        if POST_ACTION in base:
            ordered.append(base[POST_ACTION])
        return ordered

    def get_tasks(self) -> List[TaskItem]:
        """获取当前配置的任务列表"""
        return self.current_tasks

    def get_task(self, task_id: str) -> Optional[TaskItem]:
        """获取特定任务"""
        for task in self.current_tasks:
            if task.item_id == task_id:
                return task
        return None

    def _active_option_paths(self, task: TaskItem) -> set[tuple[str, ...]]:
        controller = self.get_task(_CONTROLLER_)
        resource = self.get_task(_RESOURCE_)
        resolver = OptionResolver(
            self.interface,
            selection_name(controller.task_option.get("controller_type")) if controller else "",
            selection_name(resource.task_option.get("resource")) if resource else "",
        )
        tree = resolver.for_task(task.name, task.task_option)
        return set(option_paths(tree, self.interface.get("option", {})))

    def visible_unread_options(self, task: TaskItem) -> list[str]:
        active = self._active_option_paths(task)
        tracked = {p[-1] for p in task.unread_option_paths}
        visible = {p[-1] for p in active if p[-1] not in tracked}
        visible.update(p[-1] for p in task.unread_option_paths if tuple(p) in active)
        return [name for name in task.unread_options if name in visible]

    def mark_options_read(self, task_id: str, names: list[str]) -> bool:
        """仅清除已展示任务的提醒，避免用界面快照覆盖运行期间的配置变化。"""
        task = self.get_task(task_id)
        if not task or not names or not task.unread_options:
            return False
        viewed = set(names).intersection(self.visible_unread_options(task))
        if not viewed:
            return False
        config_id = self.config_service.current_config_id
        config = self.config_service.get_config(config_id)
        if not config:
            return False
        saved = next((t for t in config.tasks if t.item_id == task_id), None)
        if not saved:
            return False
        active = self._active_option_paths(task)
        saved.unread_option_paths = [
            p for p in saved.unread_option_paths if p[-1] not in viewed or tuple(p) not in active
        ]
        viewed.difference_update(p[-1] for p in saved.unread_option_paths)
        saved.unread_options = [key for key in saved.unread_options if key not in viewed]
        if not self.config_service.update_config(config_id, config):
            return False
        task.unread_options = saved.unread_options
        task.unread_option_paths = saved.unread_option_paths
        self.signal_bus.task_updated.emit(task)
        return True

    def has_visible_pretask(self) -> bool:
        """当前 interface 与控制器/资源选择下是否应展示 PreTask。"""
        from app.core.utils.pretask_visibility import has_visible_pretask_entries

        controller_task = self.get_task(_CONTROLLER_)
        resource_task = self.get_task(_RESOURCE_)

        current_controller = ""
        if controller_task and isinstance(controller_task.task_option, dict):
            current_controller = selection_name(controller_task.task_option.get("controller_type"))

        current_resource = ""
        if resource_task and isinstance(resource_task.task_option, dict):
            current_resource = selection_name(resource_task.task_option.get("resource"))

        return has_visible_pretask_entries(
            self.interface if isinstance(self.interface, dict) else None,
            current_controller,
            current_resource,
        )

    def update_tasks(self, tasks: List[TaskItem]) -> bool:
        """Commit one batch of edits, never recreating a deleted task."""
        if not tasks:
            return True
        config_id = self.config_service.current_config_id
        config = self.config_service.get_config(config_id)
        changes = {t.item_id: t for t in tasks}
        if not config or len(changes) != len(tasks):
            return False
        for i, task in enumerate(config.tasks):
            change = changes.pop(task.item_id, None)
            if change is not None:
                config.tasks[i] = self._merge_task_edit(task, deepcopy(change))
        if changes or not self.config_service.update_config(config_id, config):
            return False
        self.publish_config(config)
        return True

    def delete_task(self, task_id: str) -> bool:
        """删除任务（基础任务不可删除）"""
        config_id = self.config_service.current_config_id
        if not config_id:
            return False

        config = self.config_service.get_config(config_id)
        if not config:
            return False

        # 查找目标任务
        target_task = None
        for task in config.tasks:
            if task.item_id == task_id:
                target_task = task
                break
        if target_task is None or target_task.is_base_task():
            return False

        # 从配置中移除任务（非基础任务）
        config.tasks = [task for task in config.tasks if task.item_id != task_id]

        # 保存配置
        if self.config_service.update_config(config_id, config):
            # 更新本地任务列表
            self._set_current_tasks(config.tasks)
            self.signal_bus.task_removed.emit(task_id)
            return True

        return False

    def get_task_execution_info(self, task_id: str) -> dict | None:
        """Preview a task using the same plan builder as a run, with secrets masked."""
        config = self.config_service.get_current_config()
        task = next((t for t in config.tasks if t.item_id == task_id), None)
        if not task or task.is_base_task():
            return None
        task.is_checked = True
        try:
            plan = build_plan(config, self.interface, RunMode(task_id=task_id))
        except CoreError:
            return None
        if not plan.tasks:
            return None
        prepared = plan.tasks[0]
        if task.is_builtin_task():
            return {"builtin": True, "builtin_key": task.builtin_key, "pipeline_override": {}}
        return {"entry": prepared.entry, "pipeline_override": prepared.override}
