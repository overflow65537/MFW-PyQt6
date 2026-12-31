from collections.abc import Callable
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEasingCurve, QEvent, QSignalBlocker, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    FlowLayout,
    InfoBar,
    InfoBarPosition,
    LineEdit,
    MessageBoxBase,
    ScrollArea,
    SimpleCardWidget,
    StrongBodyLabel,
    SubtitleLabel,
    SwitchButton,
    TextEdit,
    TogglePushButton,
)

from app.common.fluent_tooltip import apply_fluent_tooltip
from app.core.builtin_task_loader import BUILTIN_TASK_GROUP_NAME
from app.core.item import TaskItem
from app.presentation.task.config_list import ConfigListViewModel
from app.utils.config_share import (
    ConfigShareError,
    ConfigShareResourceError,
    decode_share_payload,
    validate_share_for_import,
)


class BaseAddDialog(MessageBoxBase):
    """添加类对话框的基类"""

    def __init__(self, title: str, parent=None):
        super().__init__(parent)

        # 设置对话框标题和大小
        self.titleLabel = SubtitleLabel(title, self)
        self.widget.setMinimumWidth(400)
        self.widget.setMinimumHeight(180)

        # 设置按钮文本
        self.yesButton.setText(self.tr("Confirm"))
        self.cancelButton.setText(self.tr("Cancel"))

        # 添加标题到布局
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addSpacing(10)

    def show_error(self, message: str) -> bool:
        """显示错误信息"""
        # 仍保留局部弹出的错误 InfoBar，供通用对话框使用
        InfoBar.error(
            title=self.tr("Error"),
            content=message,
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.BOTTOM_RIGHT,
            duration=5000,
            parent=self.widget,
        )
        return False


class AddConfigDialog(BaseAddDialog):
    def __init__(self, model: ConfigListViewModel, parent=None):
        super().__init__(self.tr("Add New Config"), parent)
        self.model = model
        self.target = model.configs.target
        self.version_mismatch: tuple[str, str] | None = None

        self.name_layout = QVBoxLayout()
        self.name_label = BodyLabel(self.tr("Config Name:"), self)
        self.name_edit = LineEdit(self)
        self.name_edit.setPlaceholderText(
            self.tr("Enter name, or leave empty for auto (preset name + index)")
        )
        self.name_edit.setClearButtonEnabled(True)

        self.name_layout.addWidget(self.name_label)
        self.name_layout.addWidget(self.name_edit)

        # 资源包下拉框
        self.resource_layout = QVBoxLayout()
        self.resource_label = BodyLabel(self.tr("Resource Bundle:"), self)
        self.resource_combo = ComboBox(self)

        # 组合行：下拉框 + （可选）多资源按钮
        self.resource_row_layout = QHBoxLayout()
        self.resource_row_layout.addWidget(self.resource_combo)

        # 注意：添加 bundle 功能已移至 Bundle 管理界面

        # 加载可用的资源包
        for key, label in model.bundles():
            self.resource_combo.addItem(label, userData=key)
        self.resource_layout.addWidget(self.resource_label)
        self.resource_layout.addLayout(self.resource_row_layout)

        # 预设配置下拉框
        self.preset_layout = QVBoxLayout()
        self.preset_label = BodyLabel(self.tr("Preset:"), self)
        self.preset_combo = ComboBox(self)
        self.resource_combo.currentIndexChanged.connect(self._load_presets)
        self._load_presets()
        self.preset_layout.addWidget(self.preset_label)
        self.preset_layout.addWidget(self.preset_combo)

        # 导入分享配置
        self.import_layout = QVBoxLayout()
        import_row = QHBoxLayout()
        self.import_label = BodyLabel(self.tr("Import shared config:"), self)
        self.import_switch = SwitchButton(self)
        self.import_switch.setOffText(self.tr("Off"))
        self.import_switch.setOnText(self.tr("On"))
        import_row.addWidget(self.import_label)
        import_row.addStretch()
        import_row.addWidget(self.import_switch)
        self.import_layout.addLayout(import_row)

        self.import_edit = TextEdit(self)
        self.import_edit.setPlaceholderText(self.tr("Paste shared config content here"))
        self.import_edit.setMinimumHeight(100)
        self.import_edit.setMaximumHeight(160)
        self.import_edit.hide()
        self.import_layout.addWidget(self.import_edit)
        self.import_switch.checkedChanged.connect(self._on_import_switch_changed)

        # 将布局添加到对话框
        self.viewLayout.addLayout(self.name_layout)
        self.viewLayout.addSpacing(10)
        self.viewLayout.addLayout(self.resource_layout)
        self.viewLayout.addSpacing(10)
        self.viewLayout.addLayout(self.preset_layout)
        self.viewLayout.addSpacing(10)
        self.viewLayout.addLayout(self.import_layout)

    def _on_import_switch_changed(self, checked: bool):
        """切换分享配置导入模式。"""
        self.import_edit.setVisible(checked)
        self.preset_combo.setEnabled(not checked)
        self.preset_label.setEnabled(not checked)
        if checked:
            self.widget.setMinimumHeight(380)
        else:
            self.widget.setMinimumHeight(180)
            self.import_edit.clear()

    def _load_presets(self):
        # A bundle label or translated preset title can appear more than once.
        bundle = self.resource_combo.currentData()
        self.template = self.model.configs.template(bundle) if bundle else None
        self.preset_combo.clear()
        self.preset_combo.addItem(self.tr("Default (all tasks)"))
        if self.template:
            for key, label in self.model.choices(self.template.presets):
                self.preset_combo.addItem(label, userData=key)

    def _allocate_config_display_name(self, base: str, used: set[str]) -> str | None:
        """在 base 后接序号，生成不与已有配置重名的显示名（第几份）。"""
        base = (base or "").strip()
        if not base:
            base = self.tr("Config")
        if base.lower() == "default":
            base = self.tr("Config")
        for i in range(1, 10000):
            candidate = self.tr("{0} {1}").format(base, i)
            if candidate.lower() == "default":
                continue
            if candidate not in used:
                return candidate
        return None

    def validate(self) -> bool:
        """QFluentWidgets accepts the dialog only after the command succeeded."""
        template = self.template
        if not template:
            return self.show_error(self.tr("Resource bundle not found"))
        preset = self.preset_combo.currentData()
        shared_tasks = None
        mismatch = None
        if self.import_switch.isChecked():
            text = self.import_edit.toPlainText().strip()
            if not text:
                return self.show_error(self.tr("Please paste shared config content"))
            try:
                payload = decode_share_payload(text)
                if not payload.tasks:
                    return self.show_error(self.tr("Shared config contains no tasks"))
                mismatch = validate_share_for_import(
                    payload,
                    target_bundle=template.bundle,
                    target_resource_version=template.version,
                )
            except ConfigShareResourceError as exc:
                return self.show_error(
                    self.tr(
                        'Resource mismatch: shared config is for "{0}", '
                        'but you selected "{1}".'
                    ).format(exc.shared_bundle, exc.target_bundle)
                )
            except ConfigShareError:
                return self.show_error(self.tr("Invalid shared config content"))
            shared_tasks = payload.tasks
            preset = None

        name = self.name_edit.text().strip()
        if not name:
            used = {
                str(item.get("name") or "").strip()
                for item in self.model.configs.list_configs()
            }
            base = dict(template.presets).get(preset) or self.tr("New Config")
            name = self._allocate_config_display_name(base, used)
            if not name:
                return self.show_error(
                    self.tr("Could not allocate a unique config name")
                )
            self.name_edit.setText(name)
        if name.lower() == "default":
            return self.show_error(self.tr("Cannot use 'default' as config name"))
        if not self.model.add(self.target, template, name, preset, shared_tasks):
            return self.show_error(
                QCoreApplication.translate(
                    "ConfigListToolBarWidget", "Failed to create configuration"
                )
            )
        self.version_mismatch = mismatch
        self.yesButton.setEnabled(False)
        return True


class AddTaskDialog(BaseAddDialog):
    _DEFAULT_GROUP_KEY = "__default_group__"

    def __init__(
        self,
        task_map: dict[str, dict[str, dict]],
        submit: Callable[[list[TaskItem]], bool],
        interface: dict | None = None,
        interface_path: Path | str | None = None,
        parent=None,
    ):
        # 调用基类构造函数，设置标题
        super().__init__(self.tr("Add New Task"), parent)
        self.widget.setMinimumWidth(620)
        self.widget.setMinimumHeight(500)
        self.cancelButton.setText(self.tr("Close"))
        self.yesButton.setText(self.tr("Add"))

        self.task_layout = QVBoxLayout()
        self.task_layout.setContentsMargins(0, 0, 0, 0)
        self.task_layout.setSpacing(12)

        self.task_label = CaptionLabel(self.tr("Task List"), self)
        self.task_hint = BodyLabel(
            self.tr(
                "Click to add a task. Right-click to remove one. "
                "The same task can be added multiple times."
            ),
            self,
        )
        self.task_hint.setWordWrap(True)

        self.task_scroll_area = ScrollArea(self)
        self.task_scroll_area.setWidgetResizable(True)
        self.task_scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.task_scroll_area.enableTransparentBackground()
        self.task_scroll_area.setStyleSheet("background: transparent; border: none;")
        self.task_scroll_area.viewport().setStyleSheet("background: transparent;")

        self.task_scroll_content = QWidget(self.task_scroll_area)
        self.task_scroll_content.setObjectName("taskScrollContent")
        self.task_scroll_content.setStyleSheet(
            "QWidget#taskScrollContent { background: transparent; }"
        )
        self.task_group_layout = QVBoxLayout(self.task_scroll_content)
        self.task_group_layout.setContentsMargins(8, 8, 8, 8)
        self.task_group_layout.setSpacing(12)

        self._task_button_group = QButtonGroup(self)
        self._task_button_group.setExclusive(False)
        self._task_button_group.buttonClicked.connect(self._activate_button)
        self.submit = submit
        self._selected_tasks: list[str] = []

        self.task_map = task_map
        self.interface = interface or {}
        self._interface_dir = self._normalize_interface_dir(interface_path)
        self._task_meta = self._build_task_meta()
        self._group_meta = self._build_group_meta()
        self._populate_task_groups()

        self.task_scroll_area.setWidget(self.task_scroll_content)

        self.task_layout.addWidget(self.task_label)
        self.task_layout.addWidget(self.task_hint)
        self.task_layout.addWidget(self.task_scroll_area)

        # 将布局添加到对话框
        self.viewLayout.addLayout(self.task_layout)

    def _normalize_interface_dir(self, interface_path: Path | str | None) -> Path:
        """解析当前 interface 目录，作为相对图标路径基准。"""
        if not interface_path:
            return Path.cwd()

        candidate = Path(interface_path)
        if candidate.suffix.lower() in {".json", ".jsonc"}:
            return candidate.parent.resolve()
        return candidate.resolve()

    def _build_task_meta(self) -> dict[str, dict]:
        """构建任务元数据，保留 interface 中的展示顺序。"""
        task_meta: dict[str, dict] = {}
        interface_tasks = self.interface.get("task", []) if self.interface else []

        for task in interface_tasks:
            task_name = task.get("name")
            if not isinstance(task_name, str) or task_name not in self.task_map:
                continue
            task_meta[task_name] = task

        # 兼容 task_map 中存在但 interface 未声明的任务
        for task_name in self.task_map:
            task_meta.setdefault(task_name, {"name": task_name})

        return task_meta

    def _build_group_meta(self) -> dict[str, dict]:
        """根据 interface.group 和 task.group 构建分组元数据。"""
        group_meta: dict[str, dict] = {}
        for group_def in self.interface.get("group", []) if self.interface else []:
            group_name = group_def.get("name")
            if not isinstance(group_name, str) or not group_name:
                continue
            group_meta[group_name] = group_def

        for task_def in self._task_meta.values():
            groups = task_def.get("group")
            if isinstance(groups, str):
                groups = [groups]
            if not isinstance(groups, list):
                continue
            for group_name in groups:
                if not isinstance(group_name, str) or not group_name:
                    continue
                group_meta.setdefault(group_name, {"name": group_name})

        group_meta.setdefault(
            self._DEFAULT_GROUP_KEY,
            {
                "name": self._DEFAULT_GROUP_KEY,
                "label": self.tr("Default Group"),
                "description": self.tr("Tasks without an explicit group"),
                "default_expand": True,
            },
        )
        return group_meta

    def _task_groups(self, task_def: dict) -> list[str]:
        """获取任务所属分组；未声明时归入默认分组。"""
        groups = task_def.get("group")
        if isinstance(groups, str):
            groups = [groups]
        if isinstance(groups, list):
            normalized = []
            for group_name in groups:
                if not isinstance(group_name, str):
                    continue
                group_name = group_name.strip()
                if not group_name:
                    continue
                normalized.append(group_name)
            if normalized:
                return normalized
        return [self._DEFAULT_GROUP_KEY]

    def _group_sort_key(self, group_name: str) -> tuple[int, int, str]:
        """按 interface.group 顺序排序，默认分组和内置分组放末尾。"""
        interface_groups = self.interface.get("group", []) if self.interface else []
        if group_name == BUILTIN_TASK_GROUP_NAME:
            return (3, 0, group_name)
        if group_name == self._DEFAULT_GROUP_KEY:
            return (2, 0, group_name)
        for idx, group_def in enumerate(interface_groups):
            if group_def.get("name") == group_name:
                return (0, idx, group_name)
        return (1, 0, group_name)

    def _resolve_icon(self, icon_value: str | None) -> QIcon | None:
        """解析相对路径图标，失败时返回 None。"""
        if not icon_value or not isinstance(icon_value, str):
            return None
        icon_path = Path(icon_value)
        if not icon_path.is_absolute():
            icon_path = self._interface_dir / icon_path
        if not icon_path.exists():
            return None
        icon = QIcon(str(icon_path))
        return icon if not icon.isNull() else None

    def _grouped_task_names(self) -> dict[str, list[str]]:
        """按分组收集任务名。"""
        grouped_tasks: dict[str, list[str]] = {}
        for task_name, task_def in self._task_meta.items():
            for group_name in self._task_groups(task_def):
                grouped_tasks.setdefault(group_name, []).append(task_name)
        return grouped_tasks

    def _create_group_widget(
        self, group_name: str, task_names: list[str]
    ) -> SimpleCardWidget:
        """创建单个分组卡片和动画流式布局。"""
        group_widget = SimpleCardWidget(self.task_scroll_content)
        group_layout = QVBoxLayout(group_widget)
        group_layout.setContentsMargins(16, 14, 16, 14)
        group_layout.setSpacing(8)

        group_def = self._group_meta.get(group_name, {"name": group_name})
        group_label = group_def.get("label") or group_def.get("name") or group_name
        group_title = StrongBodyLabel(str(group_label), group_widget)
        description = group_def.get("description")
        apply_fluent_tooltip(
            group_title,
            str(description) if description else None,
        )

        group_hint = CaptionLabel(
            self.tr("{} tasks").format(len(task_names)), group_widget
        )
        group_hint.setStyleSheet("color: rgba(128, 128, 128, 0.9);")

        flow_container = QWidget(group_widget)
        flow_container.setObjectName("taskFlowContainer")
        flow_container.setStyleSheet(
            "QWidget#taskFlowContainer { background: transparent; }"
        )
        flow_layout = FlowLayout(flow_container, needAni=True)
        flow_layout.setAnimation(250, QEasingCurve.Type.OutQuad)
        flow_layout.setContentsMargins(0, 2, 0, 0)
        flow_layout.setHorizontalSpacing(10)
        flow_layout.setVerticalSpacing(10)

        for task_name in task_names:
            task_button = self._create_task_button(task_name)
            flow_layout.addWidget(task_button)

        group_layout.addWidget(group_title)
        group_layout.addWidget(group_hint)
        group_layout.addWidget(flow_container)
        return group_widget

    def _create_task_button(self, task_name: str) -> TogglePushButton:
        """创建任务切换按钮。"""
        task_def = self._task_meta.get(task_name, {"name": task_name})
        task_label = task_def.get("label") or task_name
        task_button = TogglePushButton(self.task_scroll_content)
        task_button.setCheckable(True)
        task_button.setText(str(task_label))
        task_button.setMinimumHeight(38)
        task_button.setMinimumWidth(116)
        task_button.setProperty("taskName", task_name)
        task_button.setProperty("taskLabel", str(task_label))

        task_icon = self._resolve_icon(task_def.get("icon"))
        if task_icon:
            task_button.setIcon(task_icon)

        description = task_def.get("description")
        apply_fluent_tooltip(
            task_button,
            str(description) if description else None,
        )
        self._task_button_group.addButton(task_button)
        task_button.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        task_button.installEventFilter(self)
        return task_button

    def _activate_button(self, button):
        # Keyboard activation uses clicked(). Mouse presses are counted below.
        self._add_task_selection(button.property("taskName"))

    def eventFilter(self, watched, event) -> bool:
        """拦截任务按钮点击：左键增加，右键减少；每次点击都计数。"""
        if not isinstance(watched, TogglePushButton):
            return super().eventFilter(watched, event)

        task_name = str(watched.property("taskName") or "").strip()

        if event.type() == QEvent.Type.MouseButtonDblClick:
            if task_name:
                if event.button() == Qt.MouseButton.LeftButton:
                    self._add_task_selection(task_name)
                elif event.button() == Qt.MouseButton.RightButton:
                    self._remove_task_selection(task_name)
            return True

        if event.type() in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
        ):
            if event.button() not in (
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.RightButton,
            ):
                return super().eventFilter(watched, event)

            if event.type() == QEvent.Type.MouseButtonPress and task_name:
                if event.button() == Qt.MouseButton.LeftButton:
                    self._add_task_selection(task_name)
                elif event.button() == Qt.MouseButton.RightButton:
                    self._remove_task_selection(task_name)
            return True

        return super().eventFilter(watched, event)

    def _add_task_selection(self, task_name: str) -> None:
        self._selected_tasks.append(task_name)
        self._update_task_button_display(task_name)

    def _remove_task_selection(self, task_name: str) -> None:
        for i in range(len(self._selected_tasks) - 1, -1, -1):
            if self._selected_tasks[i] == task_name:
                del self._selected_tasks[i]
                break
        self._update_task_button_display(task_name)

    def _task_selection_count(self, task_name: str) -> int:
        return self._selected_tasks.count(task_name)

    def _update_task_button_display(self, task_name: str) -> None:
        for button in self._task_button_group.buttons():
            if str(button.property("taskName") or "") != task_name:
                continue
            base_label = str(button.property("taskLabel") or "")
            count = self._task_selection_count(task_name)
            with QSignalBlocker(button):
                button.setChecked(count > 0)
                button.setText(f"{base_label} ×{count}" if count else base_label)

    def _populate_task_groups(self) -> None:
        """按 group -> 动画流式布局 构建滚动内容。"""
        grouped_tasks = self._grouped_task_names()
        for group_name in sorted(grouped_tasks.keys(), key=self._group_sort_key):
            group_widget = self._create_group_widget(
                group_name, grouped_tasks[group_name]
            )
            self.task_group_layout.addWidget(group_widget)
        self.task_group_layout.addStretch(1)

    def _create_task_item(self, task_name: str) -> TaskItem:
        """根据任务名创建 TaskItem。"""
        task_def = self._task_meta.get(task_name, {})
        default_check = bool(task_def.get("default_check", True))
        task_option = deepcopy(self.task_map.get(task_name, {}))
        task_source = "builtin" if task_def.get("builtin") else "resource"
        builtin_key = str(task_def.get("builtin_key", "") or "")
        return TaskItem(
            name=task_name,
            item_id=TaskItem.generate_id(),
            is_checked=default_check,
            task_option=task_option,
            task_source=task_source,
            builtin_key=builtin_key,
        )

    def validate(self) -> bool:
        if not self._selected_tasks:
            return self.show_error(self.tr("Please select at least one task"))
        tasks = [self._create_task_item(name) for name in self._selected_tasks]
        if not self.submit(tasks):
            return self.show_error(
                QCoreApplication.translate(
                    "TaskListToolBarWidget", "Failed to add tasks"
                )
            )
        self.yesButton.setEnabled(False)
        return True
