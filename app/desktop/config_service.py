"""Desktop configuration selection and bootstrap policy."""

from collections.abc import Callable
from copy import deepcopy
from typing import Any

from PySide6.QtCore import QCoreApplication

from app.common.constants import _RESOURCE_
from app.core.config.locks import ConfigBusy, write_lock
from app.core.config.prepare import ConfigDefaults
from app.core.config.repository import ConfigLoadError, JsonConfigRepository
from app.core.item import ConfigItem
from app.core.utils.active_options import merge_option_edits
from app.desktop.contracts import EditorTarget
from app.desktop.signals import EditorSignals
from app.utils.logger import logger


class EditorRestoreError(RuntimeError):
    """The previous in-memory editor could not be rebound safely."""


def _empty_index(repo: JsonConfigRepository) -> dict:
    root = repo.main_config_path.parent.parent
    if not repo.interface and not any((root / f"interface.{ext}").exists() for ext in ("jsonc", "json")):
        raise FileNotFoundError(
            QCoreApplication.translate(
                "",
                "No valid resource configuration file found: {path_jsonc} or {path_json}\nYou downloaded the single UI, please download the resource file from the corresponding tool.",
            ).format(path_jsonc=root / "interface.jsonc", path_json=root / "interface.json")
        )
    name = repo.interface.get("name", "Default Bundle")
    return {
        "curr_config_id": "", "config_list": [],
        "bundle": {name: {"name": name, "path": "./"}},
    }


def initialize_index(repo: JsonConfigRepository, candidate: dict | None = None) -> bool:
    """Compare against absence under the same lock used by existing index writes."""
    with write_lock(repo.main_config_path):
        if repo.main_config_path.exists() or repo.main_config_path.is_symlink():
            return False
        return repo._save_json(repo.main_config_path, candidate or _empty_index(repo))


def startup_config_id(repo: JsonConfigRepository, index: dict) -> str:
    """Without an explicit selection, never promote a corrupt child into automatic repair."""
    current = index.get("curr_config_id")
    ids = index.get("config_list", [])
    if current or not ids:
        return current or ""
    for key in ids:
        try:
            repo.get(key)
        except (ConfigLoadError, ValueError):
            continue
        return key
    raise OSError("No readable configuration to select")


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

    def __init__(self, config_repo: JsonConfigRepository, signal_bus: EditorSignals):
        self.repo = config_repo
        self.signal_bus = signal_bus
        if isinstance(config_repo, JsonConfigRepository) and not config_repo.main_config_path.exists():
            self._main_config = _empty_index(config_repo)
            self._original_index = None
        else:
            self.load_main_config()

    def restore_selection(self) -> None:
        """Only desktop startup should choose an existing child in an unselected index."""
        if self.current_config_id:
            return
        existing = startup_config_id(self.repo, self._main_config)
        if existing and not self.select(existing):
            raise OSError("Could not restore the current configuration")

    def load_main_config(self) -> bool:
        """加载主配置。"""
        self._main_config = self.repo.load_main_config()
        self._original_index = deepcopy(self._main_config)
        return True

    def index_is_current(self):
        return self.repo.load_main_config() == self._original_index

    @property
    def current_config_id(self) -> str:
        """获取当前配置ID"""
        return self._main_config.get("curr_config_id", "") if self._main_config else ""

    def _replace_index(self, candidate: dict) -> bool:
        """Publish the candidate only after its exact on-disk predecessor was replaced."""
        if self.editing_blocked:
            return False
        try:
            if self._original_index is None:
                saved = initialize_index(self.repo, candidate)
            else:
                saved = self.repo.save_main_config(
                    candidate, original=self._original_index, require_unchanged=True
                )
            if not saved:
                logger.warning("Configuration index changed or could not be saved")
                return False
        except (OSError, RuntimeError, TypeError, ValueError):
            logger.exception("Could not save configuration index")
            return False
        self._main_config = candidate
        self._original_index = deepcopy(candidate)
        return True

    def select(
        self,
        value: str,
        *,
        remove: str | None = None,
        prepared: Callable[[], None] | None = None,
    ) -> bool:
        """Stage the editor, persist the index, then hand over the prepared objects."""
        if self.editing_blocked or not value or not self._main_config:
            return False
        candidate = deepcopy(self._main_config)
        if remove is not None:
            candidate["config_list"].remove(remove)
        return self._commit_selection(value, candidate, prepared=prepared)

    def refresh(self) -> bool:
        """Invalidate existing targets without rewriting the selected index."""
        return self._commit_selection(self.current_config_id, self._main_config, refresh=True)

    def _commit_selection(self, value, candidate, *, prepared=None, refresh=False):
        previous = self._main_config
        if self.editing_blocked or value not in candidate["config_list"]:
            return False
        if value == self.current_config_id and not refresh:
            return candidate == previous or self._replace_index(candidate)
        try:
            if prepared is None and self.prepare_activation:
                prepared = self.prepare_activation(value)
        except Exception:  # noqa: BLE001 - isolate document and service loader failures
            logger.exception("Failed to prepare configuration %s", value)
            return False

        if not refresh:
            candidate["curr_config_id"] = value
            if not self._replace_index(candidate):
                return False
        self.revision += 1
        try:
            if prepared:
                prepared()
        except Exception as error:  # noqa: BLE001 - always roll back a failed binding
            self.revision -= 1
            logger.exception("Failed to activate configuration %s", value)
            if not refresh and not self._replace_index(previous):
                self._main_config = previous
                self._block_editing(QCoreApplication.translate(
                    "ConfigService",
                    "Could not restore the configuration index. Editing has been disabled. Restart the application.",
                ))
            elif isinstance(error, EditorRestoreError):
                self._block_editing(QCoreApplication.translate(
                    "ConfigService",
                    "Could not restore the editor. Editing has been disabled. Restart the application.",
                ))
            elif value not in previous.get("config_list", []):
                self.signal_bus.editor_error.emit(QCoreApplication.translate(
                    "ConfigService", "Could not activate the new configuration."
                ))
            return False
        self.signal_bus.config_changed.emit(value)
        return True

    def _block_editing(self, message: str) -> None:
        self.editing_blocked = True
        self.signal_bus.editor_error.emit(message)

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
        if config_id not in self._main_config["config_list"]:
            return self.create_configs([config_data])
        return self._write_config(config_data)

    def create_configs(
        self, items: list[ConfigItem], *, activate: Callable[[], None] | None = None
    ) -> bool:
        """Publish a complete batch in one index write, even for the first launch."""
        if self.editing_blocked or not items:
            return False
        candidate = deepcopy(self._main_config)
        ids = candidate.setdefault("config_list", [])
        written = []
        key = items[0].item_id
        committed = False
        try:
            for item in items:
                key = item.item_id
                path = self.repo.config_path(key)
                if key in ids:
                    return False
                with self.repo.execution(key):
                    if path.exists() or path.is_symlink() or not self._write_config(item):
                        return False
                ids.append(key)
                written.append(item)
            if activate:
                committed = self._commit_selection(items[0].item_id, candidate, prepared=activate)
            else:
                committed = self._replace_index(candidate)
            return committed
        except ConfigBusy:
            logger.warning("Configuration ID already in use: %s", key)
            return False
        finally:
            if not committed:
                for item in written:
                    self._remove_unindexed_file(item.item_id, expected=item._original)

    def _write_config(self, config_data: ConfigItem) -> bool:
        config_id = config_data.item_id
        data = config_data.to_dict()
        try:
            saved = self.repo.save_config(
                config_id,
                data,
                original=(
                    getattr(config_data, "_original", None)
                    if config_id in self._main_config.get("config_list", []) else None
                ),
                return_snapshot=True,
            )
            if not isinstance(saved, ConfigItem):
                return False
        except (OSError, RuntimeError, KeyError, TypeError, ValueError, AttributeError):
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

    def _remove_unindexed_file(self, config_id: str, *, expected: dict | None = None) -> None:
        try:
            # A concurrent writer may already have adopted the file or replaced it.
            with write_lock(self.repo.main_config_path):
                if self.repo.main_config_path.exists():
                    index = self.repo.load_main_config()
                    ids = index.get("config_list")
                    if not isinstance(ids, list):
                        raise ValueError("Cannot verify configuration ownership")
                    if config_id in ids or config_id == index.get("curr_config_id"):
                        return
                if expected is None:
                    if self.repo.delete_config(config_id):
                        return
                else:
                    # Compare and unlink under one file lock. A different writer
                    # must never lose a replacement made during rollback.
                    path = self.repo.config_path(config_id)
                    with write_lock(path):
                        if not path.is_symlink() and self.repo.load_config(config_id) == expected:
                            path.unlink()
                            return
        except (ConfigLoadError, OSError, ValueError):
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

    def create_config(
        self, config: ConfigItem, *, activate: Callable[[], None] | None = None
    ) -> str:
        """创建新配置，统一使用 uuid 生成 id"""
        if not config.item_id:
            config.item_id = ConfigItem.generate_id()

        if config.item_id in self._main_config["config_list"]:
            return ""
        if not config.tasks:
            self.prepare_config(config, self.repo.interface)

        if self.create_configs([config], activate=activate):
            return config.item_id
        return ""

    def update_config(self, config_id: str, config_data: ConfigItem) -> bool:
        """更新配置，过期编辑不能重新创建已删除的配置。"""
        if config_id not in self._main_config.get("config_list", []):
            return False
        return self.save_config(config_id, config_data)

    def _interface_options(self) -> dict[str, Any]:
        interface = self.repo.interface if isinstance(self.repo.interface, dict) else {}
        options = interface.get("option", {})
        return options if isinstance(options, dict) else {}

    def get_current_setting_options(self) -> dict[str, Any]:
        """获取当前配置的 setting 选项（统一存储于 Resource.task_option.setting_options）。"""
        from app.core.utils.option_secret import decrypt_option_tree

        config = self.get_current_config()
        resource_task = next((task for task in config.tasks if task.item_id == _RESOURCE_), None)
        stored: dict[str, Any] = {}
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

    def update_current_setting_options(self, setting_options: dict[str, Any]) -> ConfigItem | None:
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

    def list_configs(self) -> list[dict[str, Any]]:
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

    def list_bundles(self) -> list[str]:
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

    def get_bundle_info_for_config(self, config: ConfigItem) -> dict[str, str] | None:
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
