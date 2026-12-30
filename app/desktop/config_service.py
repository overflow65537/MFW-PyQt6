"""Desktop configuration selection and bootstrap policy."""

from copy import deepcopy
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QCoreApplication

from app.utils.logger import logger
from app.common.constants import _RESOURCE_
from app.core.config.prepare import ConfigDefaults
from app.core.config.repository import JsonConfigRepository, ConfigLoadError
from app.core.utils.active_options import merge_option_edits
from app.core.item import ConfigItem
from app.desktop.signals import EditorSignals
from app.desktop.contracts import EditorTarget


def initialize_index(repo: JsonConfigRepository) -> None:
    """Only a desktop startup can bootstrap a new workspace."""
    if repo.main_config_path.exists():
        return
    root = repo.main_config_path.parent.parent
    if not repo.interface and not any((root / f"interface.{ext}").exists() for ext in ("jsonc", "json")):
        raise FileNotFoundError(
            QCoreApplication.translate(
                "",
                "No valid resource configuration file found: {path_jsonc} or {path_json}\nYou downloaded the single UI, please download the resource file from the corresponding tool.",
            ).format(path_jsonc=root / "interface.jsonc", path_json=root / "interface.json")
        )
    name = repo.interface.get("name", "Default Bundle")
    if not repo.save_main_config({
        "curr_config_id": "", "config_list": [],
        "bundle": {name: {"name": name, "path": "./"}},
    }):
        raise OSError("Could not initialize configuration index")


class ConfigService(ConfigDefaults):
    """配置服务实现"""

    editing_blocked = False
    revision = 0
    is_busy: Callable[[str], bool] | None = None
    management_allowed: Callable[[], bool] | None = None

    def can_manage_configs(self):
        return not self.editing_blocked and (
            self.management_allowed is None or self.management_allowed()
        )

    @property
    def target(self) -> EditorTarget:
        return EditorTarget(self.current_config_id, self.revision)

    def accepts(self, target: EditorTarget, *, write: bool = True) -> bool:
        if self.editing_blocked or not target.config_id or self.target != target:
            return False
        return not (write and self.is_busy and self.is_busy(target.config_id))

    prepare_activation: Callable[[str], Callable[[], None]] | None = None

    @staticmethod
    def _usable_presets_from_interface(interface: Dict[str, Any]) -> List[Dict[str, Any]]:
        raw = interface.get("preset", []) if isinstance(interface, dict) else []
        if not isinstance(raw, list):
            return []
        out: List[Dict[str, Any]] = []
        for p in raw:
            if not isinstance(p, dict):
                continue
            rk = p.get("name")
            if not isinstance(rk, str) or not rk.strip():
                continue
            if rk.strip().lower() == "default":
                continue
            out.append(p)
        return out

    @staticmethod
    def _unique_display_name(base: str, used: set[str]) -> str:
        b = base.strip() or "Config"
        if b not in used:
            return b
        i = 2
        while f"{b} ({i})" in used:
            i += 1
        return f"{b} ({i})"

    def __init__(self, config_repo: JsonConfigRepository, signal_bus: EditorSignals):
        self.repo = config_repo
        self.signal_bus = signal_bus
        self._main_config: Optional[Dict[str, Any]] = None
        self._config_changed_callback: Optional[Callable[[str], None]] = None
        # 首次无主配置：仅「Default Config」一条时，供协调器再按 preset 追加子配置
        self._bootstrap_without_curr_config: bool = False
        # 首次无主配置：interface 有可物化 preset 时，已创建 N 条子配置，供协调器逐条 init + apply_preset
        self._bootstrap_preset_pairs: List[Tuple[str, str]] = []

        if isinstance(self.repo, JsonConfigRepository):
            initialize_index(self.repo)
        self.load_main_config()
        if self._main_config and not self._main_config.get("curr_config_id"):

            # 从主配置中选取第一个 bundle，生成默认子配置
            bundle_dict = self._main_config.get("bundle", {}) or {}
            first_bundle_name = next(iter(bundle_dict.keys()), "Default Bundle")

            interface = self.repo.interface if isinstance(self.repo.interface, dict) else {}
            usable = self._usable_presets_from_interface(interface)

            if usable:
                self._main_config.setdefault("config_list", [])
                first_id: Optional[str] = None
                used_display: set[str] = set()
                for preset in usable:
                    preset_key = str(preset.get("name", "")).strip()
                    base_label = str(
                        preset.get("label") or preset.get("name") or preset_key
                    ).strip() or preset_key
                    display = self._unique_display_name(base_label, used_display)
                    used_display.add(display)
                    cfg = ConfigItem(
                        name=display,
                        item_id=ConfigItem.generate_id(),
                        tasks=[],
                        know_task=[],
                        bundle=first_bundle_name,
                        # 预设由协调器初始化，不先填入整份默认任务。
                        interface_task_list_materialized=True,
                    )
                    cid = self.create_config(cfg)
                    if cid:
                        self._bootstrap_preset_pairs.append((cid, preset_key))
                        if first_id is None:
                            first_id = cid
                if not first_id or not self.select(first_id):
                    raise OSError("Could not activate the initial preset")
            else:
                default_config_item = ConfigItem(
                    name="Default Config",
                    item_id=ConfigItem.generate_id(),
                    tasks=[],
                    know_task=[],
                    bundle=first_bundle_name,
                    interface_task_list_materialized=False,
                )

                if not self.select(self.create_config(default_config_item)):
                    raise OSError("Could not activate the default configuration")
                self._bootstrap_without_curr_config = True

    def consume_bootstrap_preset_pairs(self) -> List[Tuple[str, str]]:
        """取出并清空「按 preset 已创建的子配置」列表 (config_id, preset_name)。"""
        pairs = list(self._bootstrap_preset_pairs)
        self._bootstrap_preset_pairs = []
        return pairs

    def consume_bootstrap_without_curr_config(self) -> bool:
        """若本次构造曾因无主配置而创建默认子配置，返回 True 且仅消费一次。"""
        if self._bootstrap_without_curr_config:
            self._bootstrap_without_curr_config = False
            return True
        return False

    def register_on_change(self, callback: Callable[[str], None]) -> None:
        """注册配置变更回调，供服务协调器触发内部同步。"""
        self._config_changed_callback = callback

    def load_main_config(self) -> bool:
        """加载主配置。"""
        self._main_config = self.repo.load_main_config()
        self._original_index = deepcopy(self._main_config)
        return True

    def index_is_current(self):
        return self.repo.load_main_config() == self._original_index

    def save_main_config(self) -> bool:
        """保存主配置"""
        if self._main_config is None:
            print("没有主配置可保存")
            return False

        if not self.repo.save_main_config(self._main_config, original=self._original_index):
            return False
        self._original_index = deepcopy(self._main_config)
        return True

    @property
    def current_config_id(self) -> str:
        """获取当前配置ID"""
        return self._main_config.get("curr_config_id", "") if self._main_config else ""

    @current_config_id.setter
    def current_config_id(self, value: str) -> None:
        self.select(value)

    def _replace_index(self, candidate: dict) -> bool:
        if self.editing_blocked:
            return False
        previous = self._main_config
        self._main_config = candidate
        try:
            if self.save_main_config():
                return True
        except Exception:
            logger.exception("Could not save configuration index")
        self._main_config = previous
        return False

    def select(self, value: str, *, remove: str | None = None) -> bool:
        """Stage the editor, persist the index, then hand over the prepared objects."""
        if self.editing_blocked or not value or not self._main_config:
            return False
        previous = self._main_config
        candidate = deepcopy(previous)
        if remove is not None:
            candidate["config_list"].remove(remove)
        return self._commit_selection(value, candidate)

    def _commit_selection(self, value, candidate):
        previous = self._main_config
        if value not in candidate["config_list"]:
            return False
        if value == self.current_config_id:
            return candidate == previous or self._replace_index(candidate)
        try:
            activate = self.prepare_activation(value) if self.prepare_activation else None
        except Exception:
            logger.exception("Failed to prepare configuration %s", value)
            return False

        candidate["curr_config_id"] = value
        if not self._replace_index(candidate):
            return False
        self.revision += 1
        try:
            if activate:
                activate()
            elif self._config_changed_callback:
                self._config_changed_callback(value)
        except Exception:
            self.revision -= 1
            logger.exception("Failed to activate configuration %s", value)
            if not self._replace_index(previous):
                self.editing_blocked = True
                self._main_config = previous
                self.signal_bus.editor_error.emit(
                    QCoreApplication.translate("ConfigService",
                        "Could not restore the configuration index. Editing has been disabled. Restart the application.")
                )
            return False
        self.signal_bus.config_changed.emit(value)
        return True

    def get_current_config(self) -> ConfigItem:
        """获取当前配置"""
        if not self.current_config_id:
            raise ValueError("当前配置ID为空")
        config = self.get_config(self.current_config_id)
        if not config:
            raise ValueError("当前配置不存在")
        return config

    def get_config(self, config_id: str) -> ConfigItem | None:
        if not self._main_config or config_id not in self._main_config.get("config_list", []):
            return None
        return self.repo.get(config_id)

    def save_config(self, config_id: str, config_data: ConfigItem) -> bool:
        if self.editing_blocked or self._main_config is None or config_data.item_id != config_id:
            return False
        creating = config_id not in self._main_config["config_list"]
        if creating and self.repo.config_path(config_id).exists():
            return False
        data = config_data.to_dict()
        try:
            saved = self.repo.save_config(
                config_id,
                data,
                original=getattr(config_data, "_original", None),
                return_snapshot=True,
            )
            if not isinstance(saved, ConfigItem):
                return False
            if creating:
                candidate = deepcopy(self._main_config)
                candidate["config_list"].append(config_id)
                if not self._replace_index(candidate):
                    self._remove_unindexed_file(config_id)
                    return False
        except Exception:
            logger.exception("Could not save configuration %s", config_id)
            return False
        # Adopt device fields and run counters merged during this write.
        if saved._original != data:
            config_data.name = saved.name
            config_data.tasks = saved.tasks
            config_data.know_task = saved.know_task
            config_data.bundle = saved.bundle
            config_data.global_options = saved.global_options
            config_data.interface_task_list_materialized = saved.interface_task_list_materialized
        config_data._original = saved._original
        return True

    def _remove_unindexed_file(self, config_id: str) -> None:
        try:
            if self.repo.delete_config(config_id):
                return
        except OSError:
            logger.exception("Could not remove unindexed configuration %s", config_id)
        self.signal_bus.editor_error.emit(
            QCoreApplication.translate("ConfigService", "An unused configuration file remains at {0}")
            .format(self.repo.config_path(config_id))
        )

    def rename_config(self, config_id: str, new_name: str) -> bool:
        """重命名配置，由 Service 修改 ConfigItem 并持久化。"""
        normalized_name = str(new_name or "").strip()
        if not config_id or not normalized_name:
            return False

        config = self.get_config(config_id)
        if not config:
            return False
        if config.name == normalized_name:
            return True

        config.name = normalized_name
        return self.update_config(config_id, config)

    def create_config(self, config: ConfigItem) -> str:
        """创建新配置，统一使用 uuid 生成 id"""
        if not config.item_id:
            config.item_id = ConfigItem.generate_id()

        if config.item_id in self._main_config["config_list"]:
            return ""
        if not config.tasks:
            self.prepare_config(config, self.repo.interface)

        if self.save_config(config.item_id, config):
            return config.item_id
        return ""

    def update_config(self, config_id: str, config_data: ConfigItem) -> bool:
        """更新配置，过期编辑不能重新创建已删除的配置。"""
        if config_id not in self._main_config.get("config_list", []):
            return False
        return self.save_config(config_id, config_data)

    def _interface_options(self) -> Dict[str, Any]:
        interface = self.repo.interface if isinstance(self.repo.interface, dict) else {}
        options = interface.get("option", {})
        return options if isinstance(options, dict) else {}

    def get_current_setting_options(self) -> Dict[str, Any]:
        """获取当前配置的 setting 选项（统一存储于 Resource.task_option.setting_options）。"""
        from app.core.utils.option_secret import decrypt_option_tree

        config = self.get_current_config()
        resource_task = next((task for task in config.tasks if task.item_id == _RESOURCE_), None)
        stored: Dict[str, Any] = {}
        if resource_task and isinstance(resource_task.task_option, dict):
            setting_options = resource_task.task_option.get("setting_options")
            if isinstance(setting_options, dict):
                stored = dict(setting_options)
            else:
                # 向后兼容：迁移前可能仍在 Resource.global_options
                legacy_nested = resource_task.task_option.get("global_options")
                if isinstance(legacy_nested, dict):
                    stored = dict(legacy_nested)

        if not stored:
            # 向后兼容：历史根层 global_options
            legacy_root = getattr(config, "global_options", {})
            if isinstance(legacy_root, dict):
                stored = dict(legacy_root)

        revealed = decrypt_option_tree(stored, self._interface_options())
        return revealed if isinstance(revealed, dict) else {}

    def update_current_setting_options(self, setting_options: Dict[str, Any]) -> ConfigItem | None:
        """更新当前配置的 setting 选项（写入 Resource.task_option.setting_options）。"""
        config = self.get_current_config()
        self.prepare_config(config, self.repo.interface)
        resource_task = next((task for task in config.tasks if task.item_id == _RESOURCE_), None)
        if resource_task is None:
            return None
        if not isinstance(resource_task.task_option, dict):
            resource_task.task_option = {}
        # 表单仅提交当前资源/控制器可见的字段，保留其他环境下的选择。
        if not isinstance(setting_options, dict):
            return None
        resource_task.task_option["setting_options"] = merge_option_edits(
            resource_task.task_option.get("setting_options", {}), setting_options
        )
        resource_task.task_option.pop("global_options", None)
        config.global_options = {}
        return config if self.update_config(config.item_id, config) else None

    def delete_config(self, config_id: str) -> bool:
        if self.editing_blocked or self._main_config is None:
            return False
        with self.repo.execution(config_id):
            ids = self._main_config["config_list"]
            if config_id not in ids or len(ids) <= 1:
                return False
            target = self.current_config_id
            if target == config_id:
                target = next(key for key in ids if key != config_id)
            if not self.select(target, remove=config_id):
                return False
            # The index is authoritative. A leftover file is recoverable and must
            # not make the UI keep a nonexistent row or delete the replacement.
            self._remove_unindexed_file(config_id)
            return True

    def list_configs(self) -> List[Dict[str, Any]]:
        """列出所有配置的概要信息"""
        if self._main_config is None:
            return []
        configs = []
        for config_id in self._main_config.get("config_list", []):
            try:
                config_data = self.repo.load_config(config_id)
            except ConfigLoadError:
                # A damaged inactive configuration must not break the whole page.
                config_data = {"name": config_id}
            if config_data:
                # 只返回概要信息，不包含任务详情
                summary = {"item_id": config_id, "name": config_data.get("name", "")}
                configs.append(summary)
        return configs

    def get_bundle(self, bundle_name: str) -> dict:
        """获取bundle数据（新格式：bundle为dict，key为名字）"""
        if self._main_config and "bundle" in self._main_config:
            bundle = self._main_config["bundle"]
            if isinstance(bundle, dict) and bundle_name in bundle:
                return bundle[bundle_name]
        raise FileNotFoundError(f"Bundle {bundle_name} not found")

    def list_bundles(self) -> List[str]:
        """列出所有bundle名称（新格式：bundle为dict，key为名字）"""
        if self._main_config and "bundle" in self._main_config:
            bundle = self._main_config["bundle"]
            if isinstance(bundle, dict):
                return list(bundle.keys())
        return []

    def update_bundle(
        self,
        bundle_name: str,
        path: str,
        display_name: str | None = None,
    ) -> bool:
        """新增或更新主配置中的 bundle 索引。"""
        if self._main_config is None or not bundle_name:
            return False
        candidate = deepcopy(self._main_config)
        bundles = candidate.setdefault("bundle", {})
        if not isinstance(bundles, dict):
            bundles = {}
            candidate["bundle"] = bundles
        current = bundles.get(bundle_name, {})
        if not isinstance(current, dict):
            current = {}
        current["path"] = path
        current["name"] = display_name or str(current.get("name") or bundle_name)
        bundles[bundle_name] = current
        return self._replace_index(candidate)

    def remove_bundle_and_configs(self, bundle_name: str, ids: tuple[str, ...]) -> bool:
        """Commit the whole confirmed removal once. The caller holds all execution locks."""
        if not self.can_manage_configs() or bundle_name not in self.list_bundles():
            return False
        candidate = deepcopy(self._main_config)
        candidate["bundle"].pop(bundle_name)
        remaining = [key for key in candidate["config_list"] if key not in ids]
        if not remaining:
            return False
        candidate["config_list"] = remaining
        current = self.current_config_id
        if not self._commit_selection(current if current in remaining else remaining[0], candidate):
            return False
        for key in ids:
            self._remove_unindexed_file(key)
        return True

    def get_current_bundle(self) -> dict:
        """获取当前bundle"""
        # 使用当前配置中保存的 bundle 名称，在主配置中查找 bundle 详情
        current_config = self.get_current_config()
        bundle_name = current_config.bundle
        return self.get_bundle(bundle_name)

    # ========== bundle 辅助方法 ==========

    def get_bundle_info_for_config(self, config: ConfigItem) -> Dict[str, str] | None:
        """根据配置对象获取规范化的 bundle 信息（name/path）。"""
        if not config:
            return None

        bundle_name = config.bundle
        if not bundle_name:
            return None

        try:
            bundle_raw = self.get_bundle(bundle_name)
        except FileNotFoundError as e:
            logger.warning(f"Bundle {bundle_name} not found in main config: {e}")
            return None

        name = str(bundle_raw.get("name", bundle_name))
        path = str(bundle_raw.get("path", "./"))
        return {"name": name, "path": path}

    def get_bundle_path_for_config(self, config: ConfigItem) -> str:
        """根据配置对象获取 bundle 路径（失败时返回安全默认值 "./"）。"""
        info = self.get_bundle_info_for_config(config)
        if not info:
            return "./"
        path = info.get("path") or "./"
        return str(path)
