from pathlib import Path

import shiboken6
from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QPainter,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    Action,
    BodyLabel,
    CheckBox,
    IconWidget,
    LineEdit,
    ListWidget,
    RoundMenu,
    SubtitleLabel,
    TransparentToolButton,
    qconfig,
)
from qfluentwidgets import (
    FluentIcon as FIF,
)

from app.common.constants import _CONTROLLER_, _PRETASK_, _RESOURCE_, POST_ACTION
from app.common.fluent_tooltip import apply_fluent_tooltip
from app.presentation.task.config_list import ConfigRow
from app.presentation.task.task_list import TaskRow
from app.widget.activity_ring import ActivityRing
from app.widget.dialogs import MessageBox, MessageBoxBase
from app.widget.marquee_label import OptionLabel
from app.widget.motion import Transition
from app.widget.visual import (
    ERROR,
    INFO,
    SECONDARY,
    SUCCESS,
    TEXT,
    accent,
    alpha,
    color,
    set_text_color,
)


class ClickableLabel(BodyLabel):
    clicked = Signal()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


# 列表项基类
class BaseListItem(QWidget):
    def __init__(self, item: ConfigRow | TaskRow, parent=None):
        super().__init__(parent)
        self.item = item
        # 默认允许的状态（某些子类可能在后续重设）
        self._interface_allowed: bool = True

        self._init_ui()
        self._apply_name_color()

    def _apply_name_color(self):
        if self._interface_allowed:
            set_text_color(self.name_label, TEXT)
        else:
            set_text_color(self.name_label, ERROR)

    def _init_ui(self):
        # 基础UI布局设置
        layout = QHBoxLayout(self)
        layout.setContentsMargins(5, 2, 5, 2)
        # 确保 BaseListItem 的高度不超过 item 高度（44px）
        self.setFixedHeight(44)

        # 创建标签（子类可以重写或扩展）
        self.name_label = self._create_name_label()
        layout.addWidget(self.name_label)

        # 创建设置按钮（子类可以重写或扩展）
        self.setting_button = self._create_setting_button()
        self.setting_button.clicked.connect(self._select_in_parent_list)
        layout.addWidget(self.setting_button)

    def _create_name_label(self):
        # 子类可以重写此方法来自定义标签
        label = ClickableLabel(self.item.name)
        # 调整高度，确保总高度不超过 item 高度（44px）
        label.setFixedHeight(40)  # BaseListItem 没有 option_label，所以可以更高
        label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        return label

    def _get_display_name(self):
        """获取显示名称（优先使用 label，否则使用 name）

        仅在 TaskListItem 中重写，用于从 interface 获取 label
        """
        return self.item.name

    def _create_setting_button(self):
        # 基类默认创建设置按钮，TaskListItem 会重写为删除按钮
        button = TransparentToolButton(FIF.SETTING)
        button.setFixedSize(34, 34)
        return button

    def _select_in_parent_list(self):
        # 在父列表中选择当前项的逻辑
        parent = self.parent()
        while parent is not None:
            if isinstance(parent, ListWidget):
                for i in range(parent.count()):
                    list_item = parent.item(i)
                    widget = parent.itemWidget(list_item)
                    if widget == self:
                        parent.setCurrentItem(list_item)
                        break
                break
            parent = parent.parent()

    def enterEvent(self, event):
        """鼠标进入本行时，主动告诉父列表更新悬浮高亮。

        行组件是真实的 QWidget，会吃掉 MouseMove，父列表的 viewport 因此收不到移动，
        qfluentwidgets 只靠 viewport 的 `entered` 信号更新 `delegate.hoverRow`，高亮就会
        比鼠标慢一拍（配置行被撑满整行时几乎完全不更新）。Enter 事件不受影响，用它补齐。
        """
        super().enterEvent(event)
        parent = self.parent()
        while parent is not None:
            # 不给 list_widget 加导入依赖（会循环导入），按约定方法名调用
            setter = getattr(parent, "set_hover_item_widget", None)
            if callable(setter):
                setter(self)
                return
            parent = parent.parent()

    def _create_icon_label(
        self, icon_path: str, base_path: Path | None = None
    ) -> BodyLabel:
        """创建图标标签（通用方法，供子类复用）

        Args:
            icon_path: 图标路径（可能是相对路径或绝对路径）
            base_path: 如果 icon_path 是相对路径，相对于此路径。如果为 None，则相对于项目根目录

        Returns:
            BodyLabel 对象，已加载图标
        """
        icon_label = BodyLabel(self)
        icon_label.setFixedSize(24, 24)
        icon_label.setScaledContents(True)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # 加载图标
        self._load_icon_to_label(icon_label, icon_path, base_path)

        return icon_label

    def _load_icon_to_label(
        self, icon_label: BodyLabel, icon_path: str, base_path: Path | None = None
    ):
        """将图标加载到标签中（通用方法，供子类复用）

        Args:
            icon_label: 要加载图标的标签
            icon_path: 图标路径（可能是相对路径或绝对路径）
            base_path: 如果 icon_path 是相对路径，相对于此路径。如果为 None，则相对于项目根目录
        """
        icon_file = Path(icon_path)

        # 处理相对路径
        if not icon_file.is_absolute():
            if base_path:
                icon_file = base_path / icon_path.lstrip("./")
            else:
                # 如果是相对路径，假设相对于项目根目录
                project_root = Path.cwd()
                icon_file = project_root / icon_path.lstrip("./")

        # 加载图标
        if icon_file.exists():
            pixmap = QPixmap(str(icon_file))
            if not pixmap.isNull():
                icon_label.setPixmap(
                    pixmap.scaled(
                        24,
                        24,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )


# 任务列表项组件
class _NewOptionsDot(QWidget):
    """悬浮在任务行右上角，不挤占名称、摘要或运行状态的布局空间。"""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setFixedSize(16, 16)
        apply_fluent_tooltip(self)
        qconfig.themeColorChanged.connect(self._refresh_color)
        qconfig.themeChanged.connect(self._refresh_color)

    def _refresh_color(self, *_):
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        center = QPointF(8, 8)
        color = accent()
        glow = QRadialGradient(center, 8)
        halo = QColor(color)
        halo.setAlphaF(0.18)
        glow.setColorAt(0.4, halo)
        halo.setAlpha(0)
        glow.setColorAt(1.0, halo)
        painter.setBrush(glow)
        painter.drawEllipse(center, 8, 8)
        painter.setBrush(color)
        painter.drawEllipse(center, 3, 3)


class _ResultIcon(IconWidget):
    # Fluent wraps the base constructor in a singledispatchmethod descriptor.
    def __init__(  # pyright: ignore[reportIncompatibleVariableOverride]
        self, parent
    ):
        super().__init__(parent)
        self.setFixedSize(20, 20)
        self.emphasis = Transition(self)

    def present(self, glyph: FIF, role, animate):
        self._glyph = glyph
        self.role = role
        self.setIcon(glyph)
        self.show()
        self.emphasis.to(0, 150, start=float(animate))

    def paintEvent(self, e):
        ink = color(self.role)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(alpha(ink, 0.09 + 0.18 * self.emphasis.value))
            if self._glyph == FIF.CLOSE:
                painter.drawRoundedRect(self.rect(), 5, 5)
            else:
                painter.drawEllipse(self.rect())
            if self._glyph == FIF.SKIP_FORWARD:
                # Fluent's media glyph contains “30”. A task skip has no duration.
                painter.setBrush(ink)
                painter.drawPolygon(
                    QPolygonF([QPointF(5, 4.5), QPointF(12.5, 10), QPointF(5, 15.5)])
                )
                painter.drawRoundedRect(QRectF(13, 4.5, 2, 11), 1, 1)
            else:
                self._glyph.render(
                    painter, QRectF(self.rect()).adjusted(3, 3, -3, -3), fill=ink.name()
                )


class TaskListItem(BaseListItem):
    checkbox_changed = Signal(object, str, bool)
    run_requested = Signal(object, str, bool)
    insert_requested = Signal(object, str)
    delete_requested = Signal(object, str)

    def __init__(self, task: TaskRow, target=None, parent=None):
        self.task = task
        self.target = target
        self._new_options_dot: _NewOptionsDot | None = None
        super().__init__(task, parent)
        self.apply_row(task)
        self.checkbox.stateChanged.connect(self.on_checkbox_changed)

    @property
    def interface_allows(self) -> bool:
        return self.task.allowed

    def apply_row(self, task: TaskRow):
        previous = self.task
        self.task = self.item = task
        self._interface_allowed = task.allowed
        with QSignalBlocker(self.checkbox):
            self.checkbox.setChecked(task.is_checked)
        self.checkbox.setEnabled(task.allowed and not task.base)
        self.name_label.setText(self._get_display_name())
        self._apply_name_color()
        if previous.icon != task.icon:
            self._update_icon()
        self._set_option_summary(task.summary)
        self._update_new_options_dot()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._new_options_dot:
            self._new_options_dot.move(self.width() - self._new_options_dot.width(), 0)

    def _update_new_options_dot(self):
        unread = self.task.unread_options
        if not unread or self.task.is_base_task() or not self.interface_allows:
            if self._new_options_dot:
                self._new_options_dot.hide()
            return
        if self._new_options_dot is None:
            self._new_options_dot = _NewOptionsDot(self)
        labels = unread
        title = self.tr("New options ({count})").format(count=len(labels))
        detail = "\n".join(f"• {label}" for label in labels)
        note = self.tr("Default values have been applied.")
        dot = self._new_options_dot
        dot.setToolTip(f"{title}\n{detail}\n\n{note}")
        dot.move(self.width() - dot.width(), 0)
        dot.raise_()
        dot.show()

    def _init_ui(self):
        # 创建水平布局
        layout = QHBoxLayout(self)
        layout.setContentsMargins(5, 2, 5, 2)
        # 确保 TaskListItem 的高度不超过 item 高度（44px）
        self.setFixedHeight(44)

        # 复选框 - 任务项特有的UI元素
        self.checkbox = CheckBox()
        self.checkbox.setFixedSize(34, 34)
        self.checkbox.setChecked(self.task.is_checked)
        self.checkbox.setTristate(False)
        layout.addWidget(self.checkbox)

        # 添加图标（如果有）
        icon_path = self._get_task_icon_path()
        if icon_path:
            self.icon_label = self._create_icon_label(icon_path)
            layout.addWidget(self.icon_label)
        else:
            self.icon_label = None

        # 创建垂直布局容器（名称和选项）
        name_option_container = QWidget()
        name_option_layout = QVBoxLayout(name_option_container)
        name_option_layout.setContentsMargins(0, 0, 0, 0)
        name_option_layout.setSpacing(2)

        # 添加标签
        self.name_label = self._create_name_label()
        name_option_layout.addWidget(self.name_label)

        # 添加选项显示标签
        self.option_label = self._create_option_label()
        name_option_layout.addWidget(self.option_label)
        layout.addWidget(name_option_container, stretch=1)

        # 添加状态标志（在删除按钮之前）
        self.status_widget = self._create_status_widget()
        layout.addWidget(self.status_widget)

        # 添加删除按钮（基础任务不能删除，会禁用）
        self.setting_button = self._create_setting_button()
        self.setting_button.clicked.connect(self._on_delete_button_clicked)
        # 基础任务禁用删除按钮
        if self.task.is_base_task():
            self.setting_button.setDisabled(True)
        layout.addWidget(self.setting_button)

    def _get_task_icon_path(self) -> str | None:
        return self.task.icon or None

    def _update_icon(self):
        """更新图标显示"""
        icon_path = self._get_task_icon_path()
        layout = self.layout()

        if layout is None or not isinstance(layout, QHBoxLayout):
            return

        if icon_path:
            # 如果有图标路径
            if self.icon_label is None:
                # 如果还没有图标标签，创建并插入到 checkbox 和 name_label 之间
                self.icon_label = self._create_icon_label(icon_path)
                # 找到 checkbox 和 name_label 的位置
                checkbox_index = layout.indexOf(self.checkbox)
                layout.insertWidget(checkbox_index + 1, self.icon_label)
            else:
                # 如果已有图标标签，更新图标
                self._load_icon_to_label(self.icon_label, icon_path)
        else:
            # 如果没有图标路径，移除图标标签
            if self.icon_label is not None:
                layout.removeWidget(self.icon_label)
                self.icon_label.deleteLater()
                self.icon_label = None

    def _get_display_name(self):
        if self.task.item_id == _RESOURCE_:
            return self.tr("Resource")
        if self.task.item_id == _CONTROLLER_:
            return self.tr("Controller")
        if self.task.item_id == POST_ACTION:
            return self.tr("Post-Action")
        if self.task.item_id == _PRETASK_:
            return self.tr("PreTask")
        return self.task.name

    def _create_name_label(self):
        """创建名称标签（使用 label 而不是 name）"""
        label = ClickableLabel(self._get_display_name())
        # 调整高度，确保总高度不超过 item 高度（44px）
        # item 高度 44px = name_label + spacing(2px) + option_label
        label.setFixedHeight(30)  # 从 34 调整为 30
        label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        return label

    def _create_option_label(self):
        """创建选项显示标签（支持自动滚动，事件传递给父组件）"""
        label = OptionLabel("")
        # 调整高度，确保总高度不超过 item 高度（44px）
        # item 高度 44px = name_label(30px) + spacing(2px) + option_label(12px)
        label.setFixedHeight(12)  # 从 20 调整为 12
        label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        label.setWordWrap(False)  # 不换行
        # 切换主题会重建 Fluent 样式表，直接保留像素字号和两套文字颜色。
        font = label.font()
        font.setPixelSize(11)
        label.setFont(font)
        set_text_color(label, SECONDARY)
        # 禁用文本选择，让所有事件（点击、拖动等）直接作用于父组件 ListItem
        label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

        # 跑马灯：慢速 + 两端停顿 1s + 往返滚动
        label.setMarqueeConfig(speed_px_per_sec=25.0, interval_ms=30, pause_ms=1000)

        self._option_full_text = ""
        apply_fluent_tooltip(label)

        return label

    def _set_option_summary(self, text: str) -> None:
        """用和其他任务相同的灰色小字显示当前选择。"""
        display_text = text.strip()
        if display_text:
            self._option_full_text = display_text
            self.option_label.setToolTip(display_text)
            self.option_label.setText(display_text)
            return
        self._option_full_text = ""
        self.option_label.setText("")
        self.option_label.setToolTip("")

    def on_checkbox_changed(self, state):
        self.checkbox_changed.emit(
            self.target, self.task.item_id, state == Qt.CheckState.Checked.value
        )

    def contextMenuEvent(self, event):
        menu = RoundMenu(parent=self)
        key = self.task.item_id
        run = Action(FIF.PLAY, self.tr("Run this task"))
        run.setEnabled(not self.task.base and self.interface_allows and self.can_start)
        run.triggered.connect(lambda: self.run_requested.emit(self.target, key, False))
        menu.addAction(run)
        if not self.task.base:
            onward = Action(FIF.RIGHT_ARROW, self.tr("Run from here"))
            onward.setEnabled(run.isEnabled())
            onward.triggered.connect(
                lambda: self.run_requested.emit(self.target, key, True)
            )
            menu.addAction(onward)
        if key not in (POST_ACTION, _CONTROLLER_):
            insert = Action(FIF.ADD, self.tr("Insert task"))
            insert.setEnabled(self.editable)
            insert.triggered.connect(
                lambda: self.insert_requested.emit(self.target, key)
            )
            menu.addAction(insert)
        menu.popup(event.globalPos())
        event.accept()

    can_start = True
    editable = True

    def _create_status_widget(self):
        """创建状态标志组件"""
        widget = QWidget(self)
        widget.setFixedSize(24, 24)
        widget.hide()  # 默认隐藏
        # 创建布局用于放置状态图标或进度条
        status_layout = QHBoxLayout(widget)
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_icon = None
        self._status_progress = None
        self._current_status = ""
        self._status_layout = status_layout
        return widget

    def update_status(self, status: str, *, animate=True):
        if self.task.is_base_task():
            status = ""
        if status == self._current_status:
            return
        self._current_status = status
        if self._status_progress:
            self._status_progress.stop()
            self._status_progress.hide()
        if self._status_icon:
            self._status_icon.hide()

        if status == "running":
            label = self.tr("Running")
            if self._status_progress is None:
                self._status_progress = ActivityRing(self.status_widget, row=self)
                self._status_progress.setFixedSize(20, 20)
                self._status_progress.setStrokeWidth(2)
                self._status_layout.addWidget(self._status_progress)
            self._status_progress.show()
            self._status_progress.start()
        else:
            outcome = {
                "completed": (FIF.ACCEPT, SUCCESS, self.tr("Completed")),
                "skipped": (FIF.SKIP_FORWARD, SECONDARY, self.tr("Skipped")),
                "failed": (FIF.CLOSE, ERROR, self.tr("Failed")),
                "cancelled": (FIF.CANCEL, SECONDARY, self.tr("Cancelled")),
                "restart_success": (FIF.ROTATE, INFO, self.tr("Restarted")),
                "waiting": (FIF.HISTORY, SECONDARY, self.tr("Waiting")),
            }.get(status)
            if not outcome:
                self.status_widget.hide()
                self.status_widget.setAccessibleName("")
                self.status_widget.setToolTip("")
                return
            glyph, role, label = outcome
            if self._status_icon is None:
                self._status_icon = _ResultIcon(self.status_widget)
                self._status_layout.addWidget(self._status_icon)
            self.status_widget.show()
            self._status_icon.present(glyph, role, animate and status != "waiting")
        self.status_widget.setAccessibleName(label)
        self.status_widget.setToolTip(label)
        self.status_widget.show()

    def _create_setting_button(self):
        """重写基类方法，创建删除按钮"""
        button = TransparentToolButton(FIF.DELETE)
        button.setFixedSize(34, 34)
        apply_fluent_tooltip(button, self.tr("Delete task"))
        return button

    def _on_delete_button_clicked(self):
        if self.task.base or not self.editable:
            return
        target, key = self.target, self.task.item_id
        dialog = MessageBox(
            self.tr("Delete Task"),
            self.tr("Are you sure you want to delete task '{}'?").format(
                self._get_display_name()
            ),
            self.window(),
        )
        if dialog.exec() and shiboken6.isValid(self):
            self.delete_requested.emit(target, key)


class RenameConfigDialog(MessageBoxBase):
    """重命名配置对话框"""

    def __init__(self, current_name: str, parent=None):
        super().__init__(parent)

        # 设置对话框标题
        self.titleLabel = SubtitleLabel(self.tr("Rename config"), self)
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addSpacing(10)

        # 创建输入框布局
        name_layout = QVBoxLayout()
        name_label = BodyLabel(self.tr("Enter new config name:"), self)
        self.name_edit = LineEdit(self)
        self.name_edit.setText(current_name)
        self.name_edit.setPlaceholderText(self.tr("Enter the name of the config"))
        self.name_edit.setClearButtonEnabled(True)
        self.name_edit.selectAll()  # 选中所有文本以便快速输入

        name_layout.addWidget(name_label)
        name_layout.addWidget(self.name_edit)

        # 添加到视图布局
        self.viewLayout.addLayout(name_layout)

        # 设置对话框大小
        self.widget.setMinimumWidth(400)
        self.widget.setMinimumHeight(180)

        # 设置按钮文本
        self.yesButton.setText(self.tr("Confirm"))
        self.cancelButton.setText(self.tr("Cancel"))

        # 连接确认按钮信号
        self.yesButton.clicked.connect(self.on_confirm)

        # 设置焦点到输入框
        self.name_edit.setFocus()

    def on_confirm(self):
        """确认重命名"""
        new_name = self.name_edit.text().strip()
        if not new_name:
            # 如果名称为空，不接受
            return

        self.accept()

    def get_new_name(self) -> str:
        """获取新名称"""
        return self.name_edit.text().strip()


# 配置列表项组件
class ConfigListItem(BaseListItem):
    rename_requested = Signal(str, str)
    share_requested = Signal(str)

    def __init__(self, config: ConfigRow, parent=None):
        self._locked = False
        super().__init__(config, parent)
        self.set_runtime_state(config.phase)

    def apply_row(self, row: ConfigRow):
        self.item = row
        self.name_label.setText(row.name)
        self.set_runtime_state(row.phase)

    def set_locked(self, locked: bool):
        self._locked = bool(locked)
        # 锁定时避免给出“可操作”的指针提示
        if self._locked:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        else:
            self.unsetCursor()

    def _init_ui(self):
        # 创建水平布局
        layout = QHBoxLayout(self)
        layout.setContentsMargins(5, 2, 5, 2)

        # 添加图标（如果有）
        icon_path = self.item.icon
        if icon_path:
            self.icon_label = self._create_icon_label(icon_path)
            layout.addWidget(self.icon_label)
        else:
            self.icon_label = None

        # 添加标签
        self.name_label = self._create_name_label()
        layout.addWidget(self.name_label)

        self.runtime_indicator = ActivityRing(self, row=self)
        self.runtime_indicator.setAccessibleName(self.tr("Active configuration"))
        self.runtime_indicator.setToolTip(self.tr("Active configuration"))
        self.runtime_indicator.setFixedSize(20, 20)
        self.runtime_indicator.setStrokeWidth(2)
        self.runtime_indicator.hide()
        self._runtime_state = "idle"
        layout.addWidget(self.runtime_indicator)

        # 创建设置按钮但不添加到布局（隐藏）
        self.setting_button = self._create_setting_button()
        self.setting_button.clicked.connect(self._select_in_parent_list)
        self.setting_button.hide()  # 隐藏设置按钮

    def set_runtime_state(self, state: str) -> None:
        """Show an animated indicator while this configuration is active."""
        state_value = str(getattr(state, "value", state) or "idle").lower()
        active_states = {"starting", "running", "stopping", "finishing"}
        is_active = state_value in active_states
        was_active = self._runtime_state in active_states
        self._runtime_state = state_value

        if is_active:
            self.runtime_indicator.show()
            if not was_active:
                self.runtime_indicator.start()
            return

        if was_active:
            self.runtime_indicator.stop()
        self.runtime_indicator.hide()

    def contextMenuEvent(self, event):
        """右键菜单：复制配置 ID、更改配置名"""
        menu = RoundMenu(parent=self)

        # 添加更改配置名选项
        rename_action = Action(FIF.EDIT, self.tr("Rename config"))
        rename_action.setEnabled(not self._locked)
        rename_action.triggered.connect(self._rename_config)
        menu.addAction(rename_action)

        # 添加复制配置 ID 选项
        copy_action = Action(FIF.COPY, self.tr("Copy config ID"))
        copy_action.triggered.connect(self._copy_config_id)
        menu.addAction(copy_action)

        # 分享配置（仅任务顺序与选项）
        share_action = Action(FIF.SHARE, self.tr("Share config"))
        share_action.triggered.connect(self._share_config)
        menu.addAction(share_action)

        menu.popup(event.globalPos())
        event.accept()

    def _rename_config(self):
        if self._locked:
            return
        key, current = self.item.item_id, self.item.name
        dialog = RenameConfigDialog(current, self.window())
        if dialog.exec() and shiboken6.isValid(self):
            name = dialog.get_new_name()
            if name and name != current:
                self.rename_requested.emit(key, name)

    def _copy_config_id(self):
        QGuiApplication.clipboard().setText(self.item.item_id)

    def _share_config(self):
        self.share_requested.emit(self.item.item_id)
