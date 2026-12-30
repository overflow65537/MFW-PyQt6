from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    IconWidget,
    ListWidget,
    SimpleCardWidget,
    ToolButton,
)
from qfluentwidgets import (
    FluentIcon as FIF,
)

from app.common.fluent_tooltip import apply_fluent_tooltip
from app.common.signal_bus import signalBus
from app.desktop.coordinator import ServiceCoordinator
from app.view.task_interface.components.add_task_message_box import (
    AddConfigDialog,
    AddTaskDialog,
)
from app.view.task_interface.components.list_item import ConfigListItem, TaskListItem
from app.view.task_interface.components.list_widget import (
    ConfigListWidget,
    TaskDragListWidget,
)
from app.view.task_interface.components.panel_splitter import PANEL_SECTION_SPACING


class BaseListToolBarWidget(QWidget):
    def __init__(
        self,
        service_coordinator: ServiceCoordinator,
        parent=None,
        title_icon=None,
    ):
        super().__init__(parent)
        self.service_coordinator = service_coordinator
        self._title_icon = title_icon if title_icon is not None else FIF.FOLDER

        self._init_title()
        self._init_selection()

        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(PANEL_SECTION_SPACING)
        self.main_layout.addWidget(self.title_bar)
        self.main_layout.addWidget(self.selection_widget)

    def _init_title(self):
        """初始化标题栏"""
        # 标题（图标 + 文案）
        self.selection_title_icon = IconWidget(self._title_icon, self)
        self.selection_title_icon.setFixedSize(QSize(22, 22))
        self.selection_title = BodyLabel()
        self.selection_title.setStyleSheet("font-size: 20px;")
        self.selection_title.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.selection_title_row = QHBoxLayout()
        self.selection_title_row.setSpacing(8)
        self.selection_title_row.setContentsMargins(0, 0, 0, 0)
        self.selection_title_row.addWidget(
            self.selection_title_icon, 0, Qt.AlignmentFlag.AlignVCenter
        )
        self.selection_title_row.addWidget(
            self.selection_title, 1, Qt.AlignmentFlag.AlignVCenter
        )

        # 选择全部按钮
        self.select_all_button = ToolButton(FIF.CHECKBOX)
        apply_fluent_tooltip(self.select_all_button, self.tr("Select All"))

        # 取消选择全部
        self.deselect_all_button = ToolButton(FIF.CLEAR_SELECTION)
        apply_fluent_tooltip(self.deselect_all_button, self.tr("Deselect All"))

        # 添加
        self.add_button = ToolButton(FIF.ADD)
        apply_fluent_tooltip(self.add_button, self.tr("Add"))

        # 删除
        self.delete_button = ToolButton(FIF.DELETE)
        apply_fluent_tooltip(self.delete_button, self.tr("Delete"))

        self.title_bar = QWidget()
        self.title_bar.setFixedHeight(22)
        self.title_layout = QHBoxLayout(self.title_bar)
        self.title_layout.setContentsMargins(0, 0, 0, 0)
        self.title_layout.setSpacing(4)
        self.title_layout.addLayout(self.selection_title_row, 1)
        for button in (
            self.select_all_button,
            self.deselect_all_button,
            self.delete_button,
            self.add_button,
        ):
            button.setFixedSize(22, 22)
            self.title_layout.addWidget(button)

    def _init_task_list(self):
        """初始化任务列表"""
        self.task_list = ListWidget(parent=self)

    def _init_selection(self):
        """初始化配置选择"""
        self._init_task_list()

        # 配置选择列表布局
        self.selection_widget = SimpleCardWidget()
        self.selection_widget.setClickEnabled(False)
        self.selection_widget.setBorderRadius(8)
        self.selection_layout = QVBoxLayout(self.selection_widget)
        self.selection_layout.addWidget(self.task_list)

    def set_title(self, title: str):
        """设置标题"""
        self.selection_title.setText(title)


class ConfigListToolBarWidget(BaseListToolBarWidget):
    def __init__(self, service_coordinator: ServiceCoordinator, parent=None):
        super().__init__(
            service_coordinator=service_coordinator,
            parent=parent,
            title_icon=FIF.FOLDER,
        )

        self.service_coordinator = service_coordinator
        self._locked: bool = False

        self.select_all_button.hide()
        self.deselect_all_button.hide()

        self.add_button.clicked.connect(self.add_config)
        self.delete_button.clicked.connect(self.remove_config)

        # 设置配置列表标题
        self.set_title(self.tr("Configurations"))

    def render_permissions(self, state):
        self._locked = not state.can_manage_configs
        self.add_button.setEnabled(state.can_manage_configs)
        self.delete_button.setEnabled(
            state.can_manage_configs and bool(state.config_id)
        )
        self.task_list.render_permissions(state)

    def _init_task_list(self):
        """初始化配置列表"""
        self.task_list = ConfigListWidget(
            service_coordinator=self.service_coordinator, parent=self
        )

    def add_config(self):
        """添加配置项。"""
        if self._locked:
            signalBus.info_bar_requested.emit(
                "warning", self.tr("Task is running, configurations are locked.")
            )
            return
        # 通过对话框创建新配置
        bundles = []
        config_api = self.service_coordinator.configs
        try:
            # 通过配置 Facade 获取 bundle 列表，避免依赖内部结构
            bundle_names = config_api.list_bundles()
            for name in bundle_names:
                try:
                    info = config_api.get_bundle(name)
                except FileNotFoundError:
                    continue
                bundle_info = {
                    "name": str(info.get("name", name)),
                    "path": str(info.get("path", "")),
                }
                bundles.append(bundle_info)
        except (OSError, RuntimeError, TypeError, ValueError):
            bundles = []

        dlg = AddConfigDialog(
            resource_bundles=bundles,
            parent=self.window(),
            interface=self.service_coordinator.interface_api.data,
            service_coordinator=self.service_coordinator,
        )
        if dlg.exec():
            cfg = dlg.get_config_item()
            if cfg:
                preset_name = dlg.get_selected_preset_name()
                shared_tasks = dlg.get_shared_tasks()
                if not self.task_list.configs.add(cfg, preset_name, shared_tasks):
                    signalBus.info_bar_requested.emit(
                        "error", self.tr("Failed to create configuration")
                    )
                    return
                version_mismatch = dlg.get_share_version_mismatch()
                if version_mismatch is not None:
                    shared_ver, target_ver = version_mismatch
                    shared_label = shared_ver or self.tr("unknown")
                    target_label = target_ver or self.tr("unknown")
                    signalBus.info_bar_requested.emit(
                        "warning",
                        self.tr(
                            "Shared config version ({0}) differs from current "
                            "resource version ({1}); imported anyway."
                        ).format(shared_label, target_label),
                    )

    def remove_config(self):
        """移除配置项"""
        if self._locked:
            signalBus.info_bar_requested.emit(
                "warning", self.tr("Task is running, configurations are locked.")
            )
            return
        config_list = self.service_coordinator.configs.list_configs()
        if len(config_list) <= 1:
            signalBus.info_bar_requested.emit(
                "warning", self.tr("Cannot delete the last configuration!")
            )
            return False
        cur = self.task_list.currentItem()
        if not cur:
            return
        widget = self.task_list.itemWidget(cur)
        if not widget:
            return
        if isinstance(widget, ConfigListItem):
            cfg_id = widget.item.item_id
        else:
            cfg_id = None
        if not cfg_id:
            return
        # 调用服务删除即可,视图通过信号刷新
        if not self.task_list.configs.delete(cfg_id):
            signalBus.info_bar_requested.emit(
                "warning", self.tr("Failed to delete configuration")
            )


class TaskListToolBarWidget(BaseListToolBarWidget):
    def __init__(
        self,
        service_coordinator: ServiceCoordinator,
        parent=None,
    ):
        super().__init__(
            service_coordinator=service_coordinator,
            parent=parent,
            title_icon=FIF.APPLICATION,
        )
        self.delete_button.hide()
        # 选择全部按钮
        self.select_all_button.clicked.connect(self.select_all)
        # 取消选择全部按钮
        self.deselect_all_button.clicked.connect(self.deselect_all)
        # 添加按钮（使用 lambda 确保 idx 参数使用默认值 -2）
        self.add_button.clicked.connect(
            lambda: self.add_task(self.task_list.rows.target)
        )
        self.task_list.insert_requested.connect(self.add_task)
        # 删除按钮
        self.delete_button.clicked.connect(self.remove_selected_task)

        # 设置任务列表标题
        self.set_title(self.tr("Tasks"))

        # 初始填充任务列表
        # 不在工具栏直接刷新列表：视图会订阅 ServiceCoordinator 的信号自行更新

    def _init_task_list(self):
        """初始化任务列表"""
        self.task_list = TaskDragListWidget(
            service_coordinator=self.service_coordinator,
            parent=self,
        )

    def select_all(self):
        """选择全部"""
        self.task_list.select_all()

    def deselect_all(self):
        """取消选择全部"""
        self.task_list.deselect_all()

    def add_task(self, target, after: str | None = None):
        rows = self.task_list.rows
        if target != rows.target or not rows.current:
            return
        available = rows.additions()
        if not available:
            signalBus.info_bar_requested.emit(
                "warning", self.tr("No available tasks to add.")
            )
            return
        dialog = AddTaskDialog(
            task_map=available,
            interface=rows.interface,
            interface_path=self.service_coordinator.interface_api.path,
            parent=self.window(),
        )
        if dialog.exec():
            tasks = dialog.get_task_items()
            if tasks and not rows.tasks.insert(target, tasks, after=after):
                signalBus.info_bar_requested.emit(
                    "warning", self.tr("Failed to add tasks")
                )

    def remove_selected_task(self):
        item = self.task_list.currentItem()
        widget = self.task_list.itemWidget(item) if item else None
        if isinstance(widget, TaskListItem) and not widget.task.base:
            self.task_list.delete_task(widget.target, widget.task.item_id)
