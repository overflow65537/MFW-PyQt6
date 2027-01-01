from copy import deepcopy
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QCoreApplication,
    QObject,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
    Slot,
)

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.core.config.interface import InterfaceDocument
from app.core.config.locks import ConfigBusy
from app.core.config.repository import ConfigLoadError, JsonConfigRepository
from app.core.item import ConfigItem
from app.core.service.telemetry_service import TelemetryService
from app.desktop.bundles import BundleCatalog, repair_paths
from app.desktop.config_creation import (
    available_presets,
    build_config,
    config_template,
    controller_for,
    initial_configs,
)
from app.desktop.config_service import (
    ConfigService,
    EditorRestoreError,
    startup_config_id,
)
from app.desktop.contracts import ConfigTemplate, EditorTarget, StartResult
from app.desktop.facade import (
    ConfigFacade,
    InterfaceFacade,
    OptionFacade,
    RuntimeFacade,
    ScheduleFacade,
    TaskFacade,
)
from app.desktop.instances import InstanceManager
from app.desktop.interface_manager import InterfaceManager, get_interface_manager
from app.desktop.option_service import OptionService
from app.desktop.resource_migration import (
    RecoveryRequired,
    ResourceMigration,
    find_interface,
)
from app.desktop.runtime_context import RuntimeContext, RuntimeState
from app.desktop.schedule_service import ScheduleService
from app.desktop.signals import EditorSignals, ViewSignalBus
from app.desktop.task_service import TaskService
from app.desktop.updates import UpdateService
from app.utils.logger import logger


def open_editor_services(
    repo: JsonConfigRepository, signals: EditorSignals,
) -> tuple[ConfigService, TaskService]:
    """Load the selected configuration or build one complete initial batch."""
    configs = ConfigService(repo, signals)
    configs.restore_selection()
    tasks = TaskService(configs, signals, repo.interface)
    if not configs.current_config_id:
        bundle = next(iter(configs.list_bundles()), "Default Bundle")
        items = initial_configs(tasks, bundle)
        if not configs.create_configs(items, activate=partial(tasks.publish_config, items[0])):
            raise OSError("Could not initialize configurations")
    return configs, tasks


class _CoreUiSignalBridge(QObject):
    """将编辑器的状态转发给视图。"""

    def __init__(self, view_signals: ViewSignalBus, current):
        super().__init__()
        self._view_signals = view_signals
        self._current = current

    def _post(self, signal, *args, selection=False):
        # Capture the originating binding synchronously, then let Qt repaint.
        # Even returning to the same ID must invalidate an old form or row.
        target, task_id = self._current()

        def deliver():
            active, selected = self._current()
            if active == target and (not selection or task_id == selected):
                signal.emit(*args)

        QTimer.singleShot(0, self, deliver)

    @Slot(str)
    def forward_config_changed(self, config_id: str):
        self._post(self._view_signals.config_changed, config_id)

    @Slot()
    def forward_options_loaded(self):
        self._post(self._view_signals.options_loaded, selection=True)

    @Slot(object)
    def forward_option_updated(self, payload: object):
        self._post(self._view_signals.option_updated, payload)

    @Slot(object)
    def forward_task_updated(self, task: object):
        self._post(self._view_signals.task_modified, task)

    @Slot(list)
    def forward_schedules_changed(self, entries: list):
        self._view_signals.schedules_changed.emit(deepcopy(entries))


@dataclass(frozen=True, slots=True)
class _Editor:
    document: InterfaceDocument
    path: Path | None
    tasks: TaskService
    options: OptionService


def _file_revision(path: Path) -> tuple[int, int, int]:
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


class _EditorRequest(QObject):
    """A read-only preparation. Only the picker holding this request may commit it."""

    ready = Signal(object)

    def __init__(self, key: str, configs: ConfigService, language: str, root: Path):
        super().__init__()
        self.key = key
        self.source = configs.target
        self.language = language
        self.root = root
        self.configs = configs
        self.staging = EditorSignals(self)
        self.editor: _Editor | None = None

    def load(self):
        try:
            repo = self.configs.repo
            self.revision = _file_revision(repo.config_path(self.key))
            config = repo.get(self.key)
            path = find_interface(repo.bundle_dir(config, self.root))
            if not path:
                raise FileNotFoundError("Missing Interface")
            self.interface_revision = _file_revision(path)
            document = InterfaceDocument(path, self.language)
            # Empty ID suppresses the automatic migration/write on construction.
            tasks = TaskService(
                self.configs,
                self.staging,
                document.get_interface(),
                config_id="",
                document=document,
            )
            self.config = config
            self.changed = tasks.prepare_tasks(config)
            self.editor = _Editor(
                document, path, tasks, OptionService(tasks, self.staging)
            )
        except Exception:  # noqa: BLE001 - always return control to the picker
            logger.exception("Failed to prepare configuration %s", self.key)
        self.ready.emit(self)


class ServiceCoordinator:
    """服务协调器，整合配置、任务和选项服务"""

    def __init__(
        self,
        main_config_path: Path,
        configs_dir: Path | None = None,
        interface_path: Path | str | None = None,
    ):
        # 初始化信号总线
        self._core_signals = EditorSignals()
        self._view_signals = ViewSignalBus()

        # 存储待显示的错误信息（用于在 UI 初始化完成后显示）
        self._pending_error_message: tuple[str, str] | None = None
        self.migration = ResourceMigration(JsonConfigRepository(
            main_config_path, configs_dir or main_config_path.parent / "configs"
        ))
        self.migration.recover(bool(cfg.get(cfg.multi_resource_adaptation)))
        repair_paths(self.migration.repo)
        self._interface_path = Path(interface_path) if interface_path else self._resolve_interface_path()
        configs_dir = self.migration.repo.configs_dir

        # 先基于解析出的 interface 初始化管理器与数据，再交给仓库与服务使用
        self._interface_manager: InterfaceManager = get_interface_manager(
            interface_path=self._interface_path
        )
        self._interface: dict = self._interface_manager.get_interface()

        # 初始化存储库和服务
        self._config_repo = JsonConfigRepository(
            main_config_path, configs_dir, interface=self._interface
        )

        open_editor = partial(open_editor_services, self._config_repo, self._core_signals)
        try:
            self._config_service, self._task_service = open_editor()
        except ConfigLoadError as error:
            if not self._handle_config_load_error(error):
                raise
            self._config_service, self._task_service = open_editor()

        self._option_service = OptionService(self._task_service, self._core_signals)
        self._instances = InstanceManager(
            self._config_repo, self._view_signals, activate=self.select_config,
            refresh=self._refresh_after_run,
        )
        self._active_runtime_context = self._instances.get(self._config_service.current_config_id)
        self._config_service.prepare_activation = self._prepare_editor
        self._config_service.is_busy = self.is_configuration_running
        self._config_service.management_allowed = self._instances.can_manage_configs
        self._schedule_service = ScheduleService()

        self._configs = ConfigFacade(
            self._config_service,
            self._resolve_interface_path_from_bundle,
        )
        self._tasks = TaskFacade(self._task_service)
        self.updates = UpdateService(self._configs, self._tasks, refresh=self._refresh_updated_bundle)
        self.updates.notice.connect(signalBus.info_bar_requested)
        self._options = OptionFacade(self._option_service)
        self._schedules = ScheduleFacade(self._schedule_service)
        self._runtime = RuntimeFacade(
            lambda: self._active_runtime_context, self._instances,
            manual_check=self._check_manual,
        )
        self._interface_api = InterfaceFacade(
            self._interface_manager,
            lambda: self._interface_path,
        )

        self._core_ui_bridge = _CoreUiSignalBridge(
            self._view_signals, lambda: (self.tasks.target, self.options.binding)
        )

        # 连接信号
        self._connect_signals()

        self.bundles = BundleCatalog(
            self._config_service, self.interface_api, self._instances,
            self.updates, self.migration, self._retire_config,
        )

        logger.info(f"资源版本: {self._interface.get('version', 'unknown')}")

    def _resolve_interface_path(self) -> Path | None:
        """Resolve the selected identity without borrowing another bundle's files."""
        repo = self.migration.repo
        root = self.migration.root
        if not repo.main_config_path.exists():
            return find_interface(root)
        index = repo.load_main_config()
        bundles = index.get("bundle") or {}
        current = startup_config_id(repo, index)
        key = None
        if current:
            try:
                key = self._normalize_bundle_name(repo.load_config(current).get("bundle"))
            except ConfigLoadError:
                # ConfigService handles a corrupt active child after bootstrap.
                logger.warning("无法从当前配置 %s 读取资源名", current)
        if not key:
            key = next(iter(bundles), None)
        entry = bundles.get(key)
        if not entry:
            if key:
                raise FileNotFoundError(f"Missing bundle: {key}")
            return find_interface(root)
        directory = (root / (entry.get("path") or ".")).resolve()
        path = find_interface(directory)
        if not path:
            raise FileNotFoundError(f"Missing Interface for {key}: {directory}")
        return path

    def _normalize_bundle_name(self, raw_bundle: Any) -> str | None:
        """从配置中的 bundle 字段推断 bundle 名称。

        兼容多种旧格式：
        - 新格式："MPA"
        - 旧格式1：{"MPA": {"name": "MPA", "path": "..."}}
        - 旧格式2：{"path": "..."} 或 {"name": "MPA", "path": "..."}
        """
        if isinstance(raw_bundle, str):
            return raw_bundle or None
        if isinstance(raw_bundle, dict):
            if not raw_bundle:
                return None
            first_key = next(iter(raw_bundle.keys()))
            first_val = raw_bundle[first_key]
            if isinstance(first_val, dict) and "path" in first_val:
                return first_key
            return str(raw_bundle.get("name") or "Default Bundle")
        return None

    def _resolve_interface_path_from_bundle(self, bundle_name: str | None) -> Path | None:
        if not bundle_name:
            return None
        try:
            info = self._config_service.get_bundle(bundle_name)
        except FileNotFoundError:
            return None
        return find_interface((self.migration.root / (info.get("path") or ".")).resolve())

    def _handle_config_load_error(self, error: ConfigLoadError) -> bool:
        """只修复本次加载失败的当前子配置，不重置索引或其他配置。"""
        repo = self._config_repo
        if error.path == repo.main_config_path or not isinstance(error.cause, ValueError):
            return False
        try:
            index = repo.load_main_config()
            key = index.get("curr_config_id")
            if not key or repo.config_path(key) != error.path:
                return False
            try:
                raw = repo.load_config(key)
            except ConfigLoadError:
                raw = {}
            if raw.get("item_id") and raw["item_id"] != key:
                return False
            bundles = index.get("bundle") or {}
            bundle = self._normalize_bundle_name(raw.get("bundle"))
            if not bundle or bundle not in bundles:
                bundle = next(iter(bundles), self._interface.get("name"))
            if not isinstance(bundle, str) or not bundle:
                bundle = "Default Bundle"
            config = ConfigItem(
                name=raw.get("name") or "Default Config",
                item_id=key,
                tasks=[],
                know_task=[],
                bundle=bundle,
                interface_task_list_materialized=False,
            )
            ConfigService.prepare_config(config, self._interface)
            backup = repo.replace_broken(config)
        except (ConfigBusy, ConfigLoadError, ValueError, OSError):
            logger.exception("无法安全修复配置 %s", error.path)
            return False

        if backup is not None:
            logger.info("已备份损坏的配置到 %s，并恢复默认值", backup)
            self._pending_error_message = (
                "error",
                (
                    "Config load failed, automatically reset to default. "
                    "Backup of corrupted config file completed. "
                    f"Error details: {error}"
                ),
            )
        return True

    @property
    def migrating(self):
        return self._instances.migrating

    def restore_multi_resource(self):
        """Upgrade a legacy installation with the option set but files still in the root."""
        if cfg.get(cfg.multi_resource_adaptation) and self.migration.embedded:
            self._migrate_resources(initial=False)

    def enable_multi_resource(self) -> bool:
        if cfg.get(cfg.multi_resource_adaptation):
            return False
        try:
            self._migrate_resources(initial=True)
        except ConfigBusy:
            signalBus.info_bar_requested.emit(
                "warning",
                QCoreApplication.translate(
                    "ConfigService",
                    "Stop all tasks, previews and updates before migrating resources.",
                ),
            )
            return False
        except Exception as exc:  # noqa: BLE001 - report failures at the UI command boundary
            logger.exception("多资源迁移失败")
            signalBus.info_bar_requested.emit(
                "error",
                QCoreApplication.translate(
                    "ConfigService", "Resource migration failed: {}"
                ).format(str(exc)),
            )
            return False
        self._view_signals.resources_enabled.emit()
        return True

    def _migrate_resources(self, *, initial):
        if self.updates.busy or self._config_service.editing_blocked:
            raise ConfigBusy("Updates or editor changes are pending")

        def refresh(migrated_path):
            self._config_service.load_main_config()
            if migrated_path:
                # The active editor may refer to a different, independent bundle.
                current = self._config_service.get_current_bundle()
                if Path(current["path"]).resolve() != migrated_path.parent:
                    InterfaceManager.create_isolated(migrated_path)
                self._refresh_current_editor()

        def enable():
            current = self._config_service.get_current_bundle()
            path = find_interface(Path(current["path"]).resolve())
            if not path:
                raise FileNotFoundError("No active Interface")
            if not initial:
                return
            try:
                cfg.set(cfg.multi_resource_adaptation, True)
            except Exception:
                cfg.set(cfg.multi_resource_adaptation, False, save=False)
                raise

        self.updates.migrating = True
        try:
            with self._instances.migrating_resources():
                try:
                    active = self._config_service.get_current_bundle()
                    self.migration.run(
                        active_directory=Path(active["path"]).resolve(), reload=refresh, enable=enable
                    )
                except RecoveryRequired:
                    # Keep commands and writes blocked until startup can recover.
                    self._instances.begin_shutdown()
                    self._config_service.editing_blocked = True
                    self._instances.editing_blocked = True
                    self.updates.begin_shutdown()
                    raise
        finally:
            self.updates.migrating = False

    def _refresh_after_run(self, config_id: str) -> None:
        if config_id != self._config_service.current_config_id:
            return
        if self._active_runtime_context.inputs.changed:
            try:
                self._refresh_current_editor()
            except OSError:
                logger.exception("重新加载执行后配置失败: %s", config_id)
        else:
            self._task_service.on_config_changed(config_id)

    def get_running_config_ids(self) -> list[str]:
        return self._instances.running()

    def is_configuration_running(self, config_id: str) -> bool:
        return config_id in self._instances.running()

    def get_runtime_state(self, config_id: str) -> RuntimeState:
        return self._instances.state(config_id)

    async def stop_configuration(self, config_id: str, *, manual: bool = True) -> bool:
        return await self._instances.stop(config_id, manual=manual)

    async def stop_all_configurations(self, *, manual: bool = False) -> None:
        await self._instances.stop_all(manual=manual)

    async def shutdown_all_configurations(
        self, *, timeout: float = 5.0, manual: bool = False
    ) -> list[str]:
        """Drain runs for a desktop IPC request, allowing a subsequent restart."""
        return await self._instances.stop_all(timeout=timeout, manual=manual)

    def begin_shutdown(self):
        self._schedule_service.begin_shutdown()
        self.bundles.begin_shutdown()
        self._instances.begin_shutdown()

    async def close(self, timeout: float | None = None) -> list[str]:
        """Final GUI shutdown, including idle previews and shared pools."""
        self.begin_shutdown()
        pending = await self._instances.close(timeout=timeout)
        await self.bundles.wait_idle()
        await self._schedule_service.wait_idle()
        return pending

    async def run_configuration(
        self, config_id: str, *, clear_logs: bool = False, activate_ui: bool = False,
    ) -> bool:
        return await self._instances.start(
            config_id, clear_logs=clear_logs, activate_ui=activate_ui
        )

    def get_runtime_context(self, config_id: str | None = None) -> RuntimeContext:
        return self._instances.get(config_id or self._config_service.current_config_id)

    def _activate_runtime_context(self, config_id: str) -> RuntimeContext:
        context = self._instances.get(config_id)
        previous = getattr(self, "_active_runtime_context", None)
        if previous is context:
            return context
        self._active_runtime_context = context
        self._view_signals.active_runtime_changed.emit(config_id)
        return context

    def _connect_signals(self):
        """Connect stable editor and scheduler signals."""
        cfg.multi_instance_enabled.valueChanged.connect(self._view_signals.notify_mode_changed)
        self._core_signals.editor_error.connect(self._show_editor_error)
        self._core_signals.config_changed.connect(
            self._core_ui_bridge.forward_config_changed,
        )
        self._core_signals.options_loaded.connect(
            self._core_ui_bridge.forward_options_loaded,
        )
        self._core_signals.option_updated.connect(
            self._core_ui_bridge.forward_option_updated,
        )
        self._core_signals.task_removed.connect(self._on_task_removed)
        self._core_signals.task_updated.connect(
            self._core_ui_bridge.forward_task_updated,
        )
        self._schedule_service.schedules_changed.connect(
            self._core_ui_bridge.forward_schedules_changed,
        )
        self._schedule_service.notification_requested.connect(
            signalBus.info_bar_requested,
            Qt.ConnectionType.QueuedConnection,
        )

    def _on_task_removed(self, task_id: str):
        self.options.forget(self.tasks.target.config_id, task_id)
        if task_id == self.options.current_task_id:
            self.options.clear_selection()
        self._view_signals.task_removed.emit(task_id)

    def _show_editor_error(self, message: str) -> None:
        if self._config_service.editing_blocked:
            self._instances.editing_blocked = True
            self._view_signals.mode_changed.emit()
        signalBus.info_bar_requested.emit("error", message)

    def _prepare_editor(self, config_id: str):
        config = self._config_service.get_config(config_id)
        if not config:
            raise ValueError("Missing configuration")
        path = self._resolve_interface_path_from_bundle(config.bundle)
        if not path:
            raise FileNotFoundError("Missing Interface")
        return partial(self._activate_editor, config_id, self._stage_editor(path, config_id))

    def _stage_editor(self, path: Path, config_id: str = "") -> _Editor:
        """An empty ID builds a new editor without loading the outgoing configuration."""
        document = InterfaceManager.create_isolated(path)
        staging = EditorSignals()
        tasks = TaskService(
            self._config_service, staging, document.get_interface(),
            config_id=config_id, document=document,
        )
        return _Editor(document, path, tasks, OptionService(tasks, staging))

    def _bind_editor(self, editor: _Editor) -> None:
        self._interface_manager.install(editor.document)
        self._interface_path = editor.path
        self._config_repo.interface = self._interface = editor.document.get_interface()
        editor.tasks.signal_bus = editor.options.signal_bus = self._core_signals
        self._task_service, self._option_service = editor.tasks, editor.options
        self._tasks._bind(editor.tasks)
        self._options._bind(editor.options)

    def _activate_editor(self, config_id: str, editor: _Editor) -> None:
        previous = _Editor(
            self._interface_manager.current_document(), self._interface_path,
            self._task_service, self._option_service,
        )
        runtime = self._active_runtime_context
        try:
            self._bind_editor(editor)
            self._activate_runtime_context(config_id)
        except Exception:
            self._active_runtime_context = runtime
            try:
                self._bind_editor(previous)
            except Exception as error:
                raise EditorRestoreError("Unable to restore editor bindings") from error
            raise

    def create_config(
        self,
        target: EditorTarget,
        template: ConfigTemplate,
        name: str,
        preset_name: str | None,
        shared_tasks: list | None,
    ) -> str:
        """Reject a stale creation dialog, including a changed bundle or preset."""
        name = name.strip()
        if (
            not name or name.lower() == "default"
            or not self._config_service.accepts(target)
            or not self._config_service.can_manage_configs()
        ):
            return ""
        item = ConfigItem(name, ConfigItem.generate_id(), [], [], template.bundle)
        try:
            return self.add_config(item, preset_name, shared_tasks, template=template)
        except (OSError, AttributeError, KeyError, TypeError, ValueError, ConfigLoadError):
            logger.exception("配置创建失败，保留对话框中的输入")
            return ""

    def add_config(
        self,
        config_item: ConfigItem,
        preset_name: str | None = None,
        shared_tasks: list | None = None,
        *,
        template: ConfigTemplate | None = None,
    ) -> str:
        """Build against the requested bundle and publish only a usable editor."""
        if not self._config_service.can_manage_configs():
            return ""
        path = self._resolve_interface_path_from_bundle(config_item.bundle)
        if not path:
            logger.error("未找到配置资源包: %s", config_item.bundle)
            return ""
        # Only callers without an editor binding may supply an in-memory interface.
        editor = None
        tasks = self._task_service
        if self._config_service.prepare_activation or template or path != self._interface_path:
            editor = self._stage_editor(path)
            tasks = editor.tasks
        current = self._config_service.get_current_config()
        if template is not None:
            if config_template(config_item.bundle, path, tasks.resource_interface, current) != template:
                return ""
            controller = template.controller
        else:
            controller = controller_for(tasks.interface, config_item.bundle, current)
        preset = None
        if preset_name and shared_tasks is None:
            preset = next((
                item for key, _, item in available_presets(tasks.interface, controller)
                if key == preset_name
            ), None)
            if preset is None:
                return ""
        build_config(tasks, config_item, controller, preset, shared_tasks)

        def activate():
            tasks.publish_config(config_item)
            if editor and self._config_service.prepare_activation:
                self._activate_editor(config_item.item_id, editor)

        new_id = self._config_service.create_config(config_item, activate=activate)
        if new_id:
            self._view_signals.config_added.emit(deepcopy(config_item))
        return new_id

    def delete_config(self, config_id: str) -> bool:
        if not self._config_service.can_manage_configs() or self._instances.in_use(config_id):
            return False
        try:
            ok = self._config_service.delete_config(config_id)
        except ConfigBusy:
            logger.warning("Configuration %s is busy", config_id)
            return False
        if ok:
            self._retire_config(config_id)
        return ok

    def _retire_config(self, config_id):
        self.options.forget(config_id)
        self._instances.discard(config_id)
        self._view_signals.config_removed.emit(config_id)

    def request_config_switch(self, key: str, receiver):
        request = _EditorRequest(
            key,
            self._config_service,
            self._interface_manager.get_language(),
            self.migration.root,
        )
        request.ready.connect(receiver, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(request.load)
        return request

    def commit_config_switch(self, request: _EditorRequest) -> bool:
        """Revalidate the selection and apply migrations only for the winning click."""
        key, editor = request.key, request.editor
        configs = self._config_service
        if (
            editor is None
            or not configs.accepts(request.source, write=False)
            or request.language != self._interface_manager.get_language()
            or self._instances.closing
            or self._instances.migrating
            or not (
                self._instances.can_manage_configs()
                or self.is_configuration_running(key)
            )
        ):
            return False
        try:
            config = request.config
            path = self._resolve_interface_path_from_bundle(config.bundle)
            if (
                not path
                or path != editor.path
                or _file_revision(path) != request.interface_revision
            ):
                return False
            # Normal switches never parse the child twice. A running task may
            # have atomically replaced it with newer counters while we loaded.
            if (
                config._missing_task_ids
                or _file_revision(configs.repo.config_path(key)) != request.revision
            ):
                current = configs.get_config(key)
                if not current or current.bundle != config.bundle:
                    return False
                if not editor.tasks.load_config(current):
                    return False
            elif not editor.tasks.install_config(config, request.changed):
                return False
        except Exception:  # noqa: BLE001 - leave the previous editor active on failure
            logger.exception("Could not apply configuration %s", key)
            return False
        return configs.select(key, prepared=partial(self._activate_editor, key, editor))

    def select_config(self, config_id: str) -> bool:
        """Select the active UI configuration.

        User clicks are gated by the View lock when multi-instance is off.
        Programmatic callers such as post-action Switch Config stay allowed.
        """
        return self._config_service.select(config_id)

    # endregion

    # region 任务相关方法

    def _check_manual(self, key, task_id, target):
        target = self.tasks.target if target is None else target
        if key != target.config_id or not self._config_service.accepts(target, write=False):
            return StartResult(key, False, "missing")
        if task_id is not None:
            current = self._config_service.get_config(key)
            if not current or not any(t.item_id == task_id and not t.is_base_task() for t in current.tasks):
                return StartResult(key, False, "task_missing")
        if not self.options.flush(target):
            return StartResult(key, False, "unsaved", notified=True)
        return None

    # endregion
    def _refresh_current_editor(self):
        if not self._config_service.refresh():
            raise OSError("Could not refresh the current editor")

    def _refresh_updated_bundle(self, target):
        """Refresh a shared directory once, regardless of the submitting config."""
        path = find_interface(target.directory)
        if not path:
            raise FileNotFoundError(f"Missing Interface in {target.directory}")
        current = self._config_service.get_current_config()
        info = self._config_service.get_bundle_info_for_config(current)
        if info and Path(info["path"]).resolve() == target.directory:
            self._refresh_current_editor()
        else:
            InterfaceManager.create_isolated(path)
        self._view_signals.bundle_refreshed.emit(str(target.directory))

    def is_telemetry_forced_disabled(self) -> bool:
        return TelemetryService.is_forced_disabled(self._interface)

    @property
    def interface_path(self) -> Path | str | None:
        """返回当前生效的 interface 文件路径。"""
        return self._interface_path

    @property
    def configs(self) -> ConfigFacade:
        return self._configs

    @property
    def tasks(self) -> TaskFacade:
        return self._tasks

    @property
    def options(self) -> OptionFacade:
        return self._options

    @property
    def schedules(self) -> ScheduleFacade:
        return self._schedules

    @property
    def runtime(self) -> RuntimeFacade:
        return self._runtime

    @property
    def interface_api(self) -> InterfaceFacade:
        return self._interface_api

    @property
    def view_signals(self) -> ViewSignalBus:
        """供 View 只读订阅的域事件入口。"""
        return self._view_signals

    def get_pending_error_message(self) -> tuple[str, str] | None:
        """获取并清除待显示的错误信息

        Returns:
            tuple[str, str] | None: (level, message) 或 None
        """
        if self._pending_error_message:
            msg = self._pending_error_message
            self._pending_error_message = None
            return msg
        return None
