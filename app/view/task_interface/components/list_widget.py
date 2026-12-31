from PySide6.QtCore import (
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QListWidgetItem,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import IndeterminateProgressRing, ListWidget, SimpleCardWidget

from app.common.constants import _CONTROLLER_, _RESOURCE_
from app.common.signal_bus import signalBus
from app.core.item import ConfigItem, TaskItem
from app.desktop.coordinator import ServiceCoordinator
from app.presentation.task.config_list import ConfigListViewModel
from app.presentation.task.task_list import TaskListViewModel, TaskRow
from app.utils.logger import logger
from app.view.task_interface.components.list_item import ConfigListItem, TaskListItem


class BaseListWidget(ListWidget):
    """基础列表组件，所有子类通用拖拽功能"""

    item_selected = Signal(str)  # 列表项选择信号
    _WHEEL_SCROLL_FACTOR = 0.35  # 鼠标滚轮滚动缩放，越小越慢
    _SCROLL_SINGLE_STEP = 8

    def __init__(self, service_coordinator: ServiceCoordinator, parent=None):
        super().__init__(parent)
        self.service_coordinator = service_coordinator
        # 调低滚动步幅，避免一次滚动移动过多
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(self._SCROLL_SINGLE_STEP)
        self.currentItemChanged.connect(self._on_item_selected)
        # Qt tracks selected items across inserts and removals. The Fluent
        # delegate caches row numbers and needs to follow the same changes.
        self.model().rowsInserted.connect(self.updateSelectedRows)
        self.model().rowsRemoved.connect(self.updateSelectedRows)
        self.model().rowsMoved.connect(self.updateSelectedRows)

    def _on_item_selected(self, current, previous):
        """选中项变化时发出 item_id 信号"""
        if current:
            widget = self.itemWidget(current)
            if widget and isinstance(widget, (TaskListItem, ConfigListItem)):
                self.item_selected.emit(widget.item.item_id)

    def select_item(self, item_id: str):
        """在列表中查找并选中指定 item_id 的项（通用方法）"""
        for i in range(self.count()):
            li = self.item(i)
            widget = self.itemWidget(li)
            if (
                widget
                and isinstance(widget, (TaskListItem, ConfigListItem))
                and widget.item.item_id == item_id
            ):
                self.setCurrentItem(li)
                self.scrollToItem(li, QAbstractItemView.ScrollHint.PositionAtCenter)
                return widget
        return None

    def set_hover_item_widget(self, widget: QWidget | None) -> None:
        """把 qfluentwidgets 的悬浮高亮同步到指定行组件。

        qfluentwidgets 的 `ListBase` 只靠 viewport 的 `entered` 信号（MouseMove）更新
        `delegate.hoverRow`，但本项目每一行都是用 `setItemWidget` 放进 viewport 的真实
        QWidget：行组件会吃掉 MouseMove，viewport 只在行与行之间那几像素镂空处才收得到
        移动，于是悬浮高亮只在那几像素里更新，看起来比鼠标慢一拍（配置行被撑满整行时
        几乎完全不更新）。行组件自身的 Enter 事件是可靠的，由它来补齐。
        """
        row = -1
        if widget is not None:
            for i in range(self.count()):
                if self.itemWidget(self.item(i)) is widget:
                    row = i
                    break
            if row == -1:
                # 行正在重建/尚未挂进列表，保持现状，别把高亮清掉
                return
        if self.delegate.hoverRow == row:
            return
        self.delegate.setHoverRow(row)
        self.viewport().update()

    def wheelEvent(self, event):
        """缩小滚轮滚动幅度，提升细腻度"""
        delta = event.pixelDelta().y()
        if delta == 0:
            delta = event.angleDelta().y()
        if delta != 0 and self.verticalScrollBar():
            step = int(delta * self._WHEEL_SCROLL_FACTOR)
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - step)
            event.accept()
            return
        super().wheelEvent(event)


class SkeletonBar(QWidget):
    """用于模拟骨架占位的矩形条"""

    def __init__(self, parent=None, height: int = 10):
        super().__init__(parent)
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setStyleSheet(
            "background-color: rgba(255, 255, 255, 0.25); border-radius: 5px;"
        )


class TaskSkeletonWidget(SimpleCardWidget):
    """qfluentwidgets 风格的骨架占位器，用于在大量任务加载时缓解卡顿"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setBorderRadius(8)
        layout = QVBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(12, 12, 12, 12)

        layout.addWidget(SkeletonBar(self, height=12))
        layout.addWidget(SkeletonBar(self, height=12))


class TaskDragListWidget(BaseListWidget):
    """任务拖拽列表组件：支持拖动排序、添加、修改、删除任务（基础任务禁止删除/拖动）"""

    task_opened = Signal(str)
    run_requested = Signal(object, str, bool)
    insert_requested = Signal(object, str)
    _TASK_ITEM_HEIGHT = 44
    _DRAG_SCROLL_MARGIN = 40
    _DRAG_SCROLL_TIMER_INTERVAL_MS = 16
    _DRAG_SCROLL_MIN_STEP = 6
    _DRAG_SCROLL_MAX_STEP = 18
    _REORDER_ANIMATION_DURATION_MS = 180

    def __init__(
        self,
        service_coordinator: ServiceCoordinator,
        parent=None,
    ):
        super().__init__(service_coordinator, parent)
        self.rows = TaskListViewModel(
            service_coordinator.tasks, service_coordinator.options
        )
        self._can_start = True
        self._editable = True
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

        self._fade_effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._fade_effect)
        self._fade_effect.setOpacity(1.0)
        self._fade_out = QPropertyAnimation(self._fade_effect, b"opacity", self)
        self._fade_out.setDuration(80)
        self._fade_out.setStartValue(1.0)
        self._fade_out.setEndValue(0.0)
        self._fade_out.setEasingCurve(QEasingCurve.Type.InQuad)
        self._fade_in = QPropertyAnimation(self._fade_effect, b"opacity", self)
        self._fade_in.setDuration(100)
        self._fade_in.setStartValue(0.0)
        self._fade_in.setEndValue(1.0)
        self._fade_in.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_out.finished.connect(self._on_fade_out_finished)
        self._fade_in.finished.connect(self._on_fade_in_finished)
        self._pending_refresh = False
        # 资源/控制器变更触发列表刷新后，恢复对应任务的选中态
        self._pending_restore_item_id: str | None = None
        self._list_render_generation: int = 0
        # 刷新渲染期间抑制选中通知，避免中途落到 resource 再被 restore 拉回
        self._suppress_selection_notify: bool = False

        # 维护 task_id -> widget 的映射，避免重复遍历列表
        self._task_widgets: dict[str, TaskListItem] = {}
        self._skeleton_items: list[QListWidgetItem] = []
        self._pending_tasks: list[TaskRow] = []
        self._render_index: int = 0
        self._loading_tasks: bool = False

        self._init_loading_overlay()

        self.item_selected.connect(self._on_item_selected_to_service)
        self.itemClicked.connect(self._on_task_opened)
        self.service_coordinator.view_signals.config_changed.connect(
            self._on_config_changed
        )
        # 监听资源变化信号，更新任务列表
        self.service_coordinator.view_signals.option_updated.connect(
            self._on_resource_changed
        )
        service_coordinator.view_signals.task_modified.connect(self.modify_task)
        service_coordinator.view_signals.task_removed.connect(self.remove_task)

        self._runtime_events = None
        self._bind_statuses()
        service_coordinator.view_signals.active_runtime_changed.connect(
            self._bind_statuses
        )

        self._bulk_toggle_queue: list[str] = []
        self._bulk_toggle_timer = QTimer(self)
        self._bulk_toggle_timer.setSingleShot(True)
        self._bulk_toggle_timer.timeout.connect(self._process_bulk_toggle_step)

        # 拖拽时自动滚动相关
        self._drag_scroll_timer = QTimer(self)
        self._drag_scroll_timer.timeout.connect(self._on_drag_scroll_timer)
        self._drag_scroll_direction = 0  # -1: 向上, 1: 向下, 0: 不滚动
        self._drag_scroll_step = self._DRAG_SCROLL_MIN_STEP
        self._is_dragging = False
        self._reorder_animation_group: QParallelAnimationGroup | None = None

        self.update_list()

    def set_editable(self, enabled: bool, can_start: bool = True) -> None:
        """切换配置后按批次创建的新行也必须遵守当前的编辑状态。"""
        self._editable = enabled
        self._can_start = can_start
        self.setDragEnabled(enabled)
        self.setAcceptDrops(enabled)
        if not enabled:
            self._cancel_bulk_toggle()
        for widget in self._task_widgets.values():
            self._apply_row_editability(widget)

    def _apply_row_editability(self, widget: TaskListItem) -> None:
        widget.editable = self._editable
        widget.can_start = self._can_start
        editable = self._editable and not widget.task.is_base_task()
        widget.checkbox.setEnabled(editable and widget.interface_allows)
        widget.setting_button.setEnabled(editable)

    def _on_item_selected_to_service(self, item_id: str):
        if self._suppress_selection_notify or self._loading_tasks:
            return
        self.rows.select(item_id)

    def _on_task_opened(self, item):
        """仅响应用户点击和键盘选择，恢复高亮或勾选任务不算查看。"""
        if self._suppress_selection_notify or self._loading_tasks or item is None:
            return
        widget = self.itemWidget(item)
        if (
            self.rows.current
            and isinstance(widget, TaskListItem)
            and widget.task.unread_options
        ):
            self.task_opened.emit(widget.task.item_id)

    def keyPressEvent(self, event):
        previous = self.currentItem()
        super().keyPressEvent(event)
        if self.currentItem() != previous or event.key() in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            self._on_task_opened(self.currentItem())

    def _on_item_selected(self, current, previous):
        """选中项变化时发出 item_id 信号；刷新渲染期间忽略，防止中途切到 resource。"""
        if self._suppress_selection_notify or self._loading_tasks:
            return
        super()._on_item_selected(current, previous)

    def dragMoveEvent(self, event):
        """拖拽移动事件：检测鼠标位置并触发自动滚动，同时允许滚轮滚动"""
        self._is_dragging = True
        super().dragMoveEvent(event)
        self._update_drag_scroll_state(event.pos())

    def _on_drag_scroll_timer(self):
        """拖拽自动滚动定时器回调"""
        if not self._is_dragging or self._drag_scroll_direction == 0:
            self._stop_drag_scroll()
            return

        scroll_bar = self.verticalScrollBar()
        if not scroll_bar:
            return

        new_value = scroll_bar.value() + (
            self._drag_scroll_step * self._drag_scroll_direction
        )
        new_value = max(scroll_bar.minimum(), min(scroll_bar.maximum(), new_value))
        if new_value == scroll_bar.value():
            self._stop_drag_scroll()
            return
        scroll_bar.setValue(new_value)

    def _update_drag_scroll_state(self, pos: QPoint) -> None:
        """根据拖拽位置更新自动滚动状态。"""
        if not self._is_dragging:
            self._stop_drag_scroll()
            return

        viewport_rect = self.viewport().rect()
        if not viewport_rect.contains(pos):
            self._stop_drag_scroll()
            return

        scroll_direction = 0
        step = self._DRAG_SCROLL_MIN_STEP
        pos_y = pos.y()
        viewport_height = viewport_rect.height()
        margin = max(1, min(self._DRAG_SCROLL_MARGIN, viewport_height // 2))

        if pos_y < margin:
            scroll_direction = -1
            strength = (margin - pos_y) / margin
            step = self._drag_scroll_step_for_strength(strength)
        elif pos_y > viewport_height - margin:
            scroll_direction = 1
            strength = (pos_y - (viewport_height - margin)) / margin
            step = self._drag_scroll_step_for_strength(strength)

        if scroll_direction == 0:
            self._stop_drag_scroll()
            return

        self._drag_scroll_direction = scroll_direction
        self._drag_scroll_step = step
        if not self._drag_scroll_timer.isActive():
            self._drag_scroll_timer.start(self._DRAG_SCROLL_TIMER_INTERVAL_MS)

    def _drag_scroll_step_for_strength(self, strength: float) -> int:
        strength = max(0.0, min(1.0, strength))
        scroll_range = self._DRAG_SCROLL_MAX_STEP - self._DRAG_SCROLL_MIN_STEP
        return self._DRAG_SCROLL_MIN_STEP + int(scroll_range * strength)

    def _stop_drag_scroll(self) -> None:
        self._drag_scroll_timer.stop()
        self._drag_scroll_direction = 0
        self._drag_scroll_step = self._DRAG_SCROLL_MIN_STEP

    def wheelEvent(self, event):
        """重写滚轮事件，确保在拖拽期间也能使用滚轮滚动"""
        # 即使在拖拽期间也允许滚轮滚动
        delta = event.pixelDelta().y()
        if delta == 0:
            delta = event.angleDelta().y()
        if delta != 0 and self.verticalScrollBar():
            step = int(delta * self._WHEEL_SCROLL_FACTOR)
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - step)
            if self._is_dragging:
                self._update_drag_scroll_state(event.position().toPoint())
            event.accept()
            return
        super().wheelEvent(event)

    def dragLeaveEvent(self, event):
        """拖拽离开事件：停止自动滚动"""
        self._stop_drag_scroll()
        self._is_dragging = False
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        previous_tasks = self._collect_task_items()
        previous_order = [task.item_id for task in previous_tasks]
        previous_positions = self._capture_task_widget_positions()
        protected = self._protected_positions(previous_tasks)

        self._stop_drag_scroll()
        self._is_dragging = False

        if self._is_drop_target_protected(event.pos(), protected):
            event.ignore()
            return

        super().dropEvent(event)
        self._handle_drop_result(
            previous_tasks, previous_order, protected, previous_positions, event
        )

    def _handle_drop_result(
        self,
        previous_tasks: list[TaskRow],
        previous_order: list[str],
        protected: dict[int, str],
        previous_positions: dict[str, QPoint],
        event,
    ) -> None:
        """统一处理 drop 后的校验、回滚、持久化与动画。"""
        current_tasks = self._collect_task_items()
        if not current_tasks:
            self._restore_order(previous_order)
            event.ignore()
            return

        current_order = [task.item_id for task in current_tasks]
        if current_order == previous_order:
            return

        if not self._is_valid_drop_result(current_tasks, protected):
            self._restore_order(previous_order)
            event.ignore()
            return

        if not self.rows.reorder(current_order):
            self.update_list()
            event.ignore()
            return
        self._animate_reorder(previous_positions)

    def _is_valid_drop_result(
        self, current_tasks: list[TaskRow], protected: dict[int, str]
    ) -> bool:
        """校验拖拽结果是否合法。"""
        return self._base_positions_intact(current_tasks, protected)

    def _is_drop_target_protected(self, pos: QPoint, protected: dict[int, str]) -> bool:
        """在 drop 前快速判断目标行是否命中受保护槽位。"""
        if not protected:
            return False

        target_row = self.indexAt(pos).row()
        if target_row == -1:
            target_row = self.count() - 1
        return target_row in protected

    def _on_config_changed(self, config_id: str) -> None:
        """Reload tasks when user switches configuration."""
        self._cancel_bulk_toggle()
        self._list_render_generation += 1
        self._pending_restore_item_id = None
        if self._fade_out.state() == QPropertyAnimation.State.Running:
            self._pending_refresh = True
            return
        if self._fade_in.state() == QPropertyAnimation.State.Running:
            self._fade_in.stop()
        self._pending_refresh = True
        self._show_loading_overlay()
        self._fade_out.start()
        self.clearSelection()

    def _on_resource_changed(self, options: dict) -> None:
        """当选项变化时，更新任务列表显示"""
        # 资源或控制器变化时，刷新任务列表（会重新计算 is_hidden）
        if "resource" in options or "controller_type" in options:
            # 同 payload 含两者时控制器优先（换控制器可能顺带改兼容资源）
            if "controller_type" in options:
                self._pending_restore_item_id = _CONTROLLER_
            else:
                self._pending_restore_item_id = _RESOURCE_
            self.update_list()
        elif options:
            key = self.service_coordinator.options.current_task_id
            if key and self.rows.current:
                self._refresh_row(key)

    def _on_fade_out_finished(self) -> None:
        if not self._pending_refresh:
            self._fade_in.start()
            return
        pending = self._pending_refresh
        self._pending_refresh = False

        if pending:
            self.update_list()
        self._fade_in.start()

    def _on_fade_in_finished(self) -> None:
        self._hide_loading_overlay()

    def update_list(self):
        """刷新任务列表UI（先显示骨架占位，再逐项渲染）"""
        self._cancel_bulk_toggle()
        self._stop_drag_scroll()
        self._stop_reorder_animation()
        # 整段重建期间屏蔽选中信号，避免逐项变可选时短暂选中 resource
        self._suppress_selection_notify = True
        self.blockSignals(True)
        self.clear()
        self.setCurrentRow(-1)
        self._task_widgets.clear()
        self._skeleton_items.clear()
        task_list = self.rows.load()
        self._pending_tasks = task_list
        self._render_index = 0
        self._loading_tasks = bool(task_list)
        self._list_render_generation += 1
        render_generation = self._list_render_generation
        self._add_task_skeletons(len(task_list))
        if self._pending_tasks:
            QTimer.singleShot(
                5, self, lambda: self._render_pending_task(render_generation)
            )
        else:
            self._loading_tasks = False
            self._restore_pending_selection()

    def _restore_pending_selection(self) -> None:
        """列表刷新完成后，恢复控制器/资源选中态。

        服务层已是目标任务时仅恢复列表高亮，避免重复 select_task 触发
        options_loaded 重建右侧面板。
        """
        item_id = self._pending_restore_item_id
        self._pending_restore_item_id = None
        self._loading_tasks = False

        target_item = None
        if item_id:
            for i in range(self.count()):
                li = self.item(i)
                widget = self.itemWidget(li)
                if (
                    widget
                    and isinstance(widget, TaskListItem)
                    and widget.item.item_id == item_id
                ):
                    target_item = li
                    break

        current_task_id = self.service_coordinator.options.current_task_id
        if target_item is not None and current_task_id == item_id:
            # 仍保持屏蔽：只恢复高亮，不通知服务层
            self.setCurrentItem(target_item)
            self.scrollToItem(
                target_item, QAbstractItemView.ScrollHint.PositionAtCenter
            )
            self.blockSignals(False)
            self._suppress_selection_notify = False
            return

        self.blockSignals(False)
        self._suppress_selection_notify = False
        if target_item is not None and item_id:
            self.select_item(item_id)

    def _add_task_skeletons(self, count: int):
        """根据任务数量先添加骨架占位，避免一次性渲染卡顿"""
        for _ in range(count):
            list_item = QListWidgetItem()
            list_item.setSizeHint(QSize(0, self._TASK_ITEM_HEIGHT))
            list_item.setFlags(Qt.ItemFlag.NoItemFlags)
            skeleton = TaskSkeletonWidget(self)
            self.addItem(list_item)
            self.setItemWidget(list_item, skeleton)
            self._skeleton_items.append(list_item)

    def _render_pending_task(self, render_generation: int):
        """逐项替换骨架为真实任务组件，确保 UI 不被阻塞"""
        if render_generation != self._list_render_generation or not self.rows.current:
            return
        if self._render_index >= len(self._pending_tasks):
            self._pending_tasks = []
            self._skeleton_items.clear()
            self._restore_pending_selection()
            return

        task = self._pending_tasks[self._render_index]
        self._render_task_at_index(self._render_index, task)
        # 目标项一渲染完就先视觉选中（信号仍屏蔽），减少空白闪烁
        if (
            self._pending_restore_item_id
            and task.item_id == self._pending_restore_item_id
        ):
            widget = self._task_widgets.get(task.item_id)
            if widget is not None:
                for i in range(self.count()):
                    li = self.item(i)
                    if self.itemWidget(li) is widget:
                        self.setCurrentItem(li)
                        break
        self._render_index += 1
        QTimer.singleShot(5, self, lambda: self._render_pending_task(render_generation))

    def _render_task_at_index(self, index: int, task: TaskRow):
        if index < len(self._skeleton_items):
            list_item = self._skeleton_items[index]
        else:
            list_item = QListWidgetItem()
            list_item.setSizeHint(QSize(0, self._TASK_ITEM_HEIGHT))
            self.addItem(list_item)
            self._skeleton_items.append(list_item)

        placeholder = self.itemWidget(list_item)
        if isinstance(placeholder, TaskSkeletonWidget):
            placeholder.deleteLater()

        task_widget = self._make_row(task)

        flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        if not task.is_base_task():
            flags |= Qt.ItemFlag.ItemIsDragEnabled
        else:
            flags &= ~Qt.ItemFlag.ItemIsDragEnabled

        list_item.setFlags(flags)
        self.setItemWidget(list_item, task_widget)
        self._task_widgets[task.item_id] = task_widget
        self._apply_row_editability(task_widget)

        status = self.service_coordinator.runtime.task_status(task.item_id)
        if status:
            task_widget.update_status(status)

    def _make_row(self, task):
        widget = TaskListItem(task, self.rows.target)
        widget.checkbox_changed.connect(self._on_task_checkbox_changed)
        widget.insert_requested.connect(self.insert_requested)
        widget.run_requested.connect(self.run_requested)
        widget.delete_requested.connect(self.delete_task)
        return widget

    def delete_task(self, target, key):
        if self._editable and not self.rows.tasks.remove(target, key):
            signalBus.info_bar_requested.emit(
                "warning", self.tr("Failed to delete task")
            )

    def modify_task(self, task: TaskItem):
        # A queued event identifies the row; read its current value from Desktop.
        self._refresh_row(task.item_id)

    def _refresh_row(self, key: str):
        if not self.rows.current:
            return
        task = self.rows.row(key)
        widget = self._task_widgets.get(key)
        if task is None:
            self.remove_task(key)
        elif widget:
            widget.render(task)
            self._apply_row_editability(widget)
        elif self._loading_tasks:
            for index, row in enumerate(self._pending_tasks):
                if row.item_id == key:
                    self._pending_tasks[index] = task
                    return
            self.update_list()
        else:
            self.rows.refresh_order()
            self._stop_reorder_animation()
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, self._TASK_ITEM_HEIGHT))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsDragEnabled)
            widget = self._make_row(task)
            self._apply_row_editability(widget)
            self.insertItem(self.rows.visible_ids.index(key), item)
            self.setItemWidget(item, widget)
            self._task_widgets[key] = widget

    def remove_task(self, task_id: str):
        if not self.rows.current:
            return
        if self._loading_tasks:
            self.update_list()
            return
        self._stop_reorder_animation()
        self.rows.refresh_order()
        index = self._find_row_by_task_id(task_id)
        if index >= 0:
            widget = self._task_widgets.pop(task_id)
            self.takeItem(index)
            widget.deleteLater()

    def _collect_task_items(self) -> list[TaskRow]:
        """Collect visible rows from current widgets for ordering checks."""
        tasks: list[TaskRow] = []
        for i in range(self.count()):
            item = self.item(i)
            widget = self.itemWidget(item)
            if isinstance(widget, TaskListItem):
                tasks.append(widget.task)
        return tasks

    def _protected_positions(self, tasks: list[TaskRow]) -> dict[int, str]:
        """Record base task rows that must remain fixed during drag."""
        return {
            idx: task.item_id for idx, task in enumerate(tasks) if task.is_base_task()
        }

    def _base_positions_intact(
        self, tasks: list[TaskRow], protected: dict[int, str]
    ) -> bool:
        """Verify base tasks still occupy their original rows after a drop."""
        for idx, expected_id in protected.items():
            if idx < 0 or idx >= len(tasks):
                return False
            if tasks[idx].item_id != expected_id:
                return False
        return True

    def _restore_order(self, order: list[str]) -> None:
        """Restore original order if a drop violates base task constraints."""
        self._stop_reorder_animation()
        for target_index, task_id in enumerate(order):
            current_index = self._find_row_by_task_id(task_id)
            if current_index == -1 or current_index == target_index:
                continue
            list_item = self.item(current_index)
            widget = self.itemWidget(list_item)
            list_item = self.takeItem(current_index)
            if list_item is None:
                continue
            self.insertItem(target_index, list_item)
            if widget is not None:
                self.setItemWidget(list_item, widget)

    def _find_row_by_task_id(self, task_id: str) -> int:
        for row in range(self.count()):
            widget = self.itemWidget(self.item(row))
            if isinstance(widget, TaskListItem) and widget.task.item_id == task_id:
                return row
        return -1

    def _capture_task_widget_positions(self) -> dict[str, QPoint]:
        """记录当前可见任务项的位置，用于 drop 后平滑过渡。"""
        positions: dict[str, QPoint] = {}
        for row in range(self.count()):
            item = self.item(row)
            widget = self.itemWidget(item)
            if isinstance(widget, TaskListItem):
                positions[widget.task.item_id] = widget.pos()
        return positions

    def _animate_reorder(self, previous_positions: dict[str, QPoint]) -> None:
        """对发生位移的可见任务项执行平滑移动动画。"""
        self._stop_reorder_animation()

        group = QParallelAnimationGroup(self)
        for row in range(self.count()):
            item = self.item(row)
            widget = self.itemWidget(item)
            if not isinstance(widget, TaskListItem):
                continue

            start_pos = previous_positions.get(widget.task.item_id)
            end_pos = widget.pos()
            if start_pos is None or start_pos == end_pos:
                continue

            animation = QPropertyAnimation(widget, b"pos", group)
            animation.setDuration(self._REORDER_ANIMATION_DURATION_MS)
            animation.setStartValue(start_pos)
            animation.setEndValue(end_pos)
            animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            group.addAnimation(animation)

        if group.animationCount() == 0:
            group.deleteLater()
            return

        self._reorder_animation_group = group

        def _cleanup() -> None:
            if self._reorder_animation_group is group:
                self._reorder_animation_group = None
            group.deleteLater()

        group.finished.connect(_cleanup)
        group.start()

    def _stop_reorder_animation(self) -> None:
        """停止仍在进行的重排动画，避免刷新与拖拽互相覆盖。"""
        if self._reorder_animation_group is None:
            return
        group = self._reorder_animation_group
        self._reorder_animation_group = None
        group.stop()
        group.deleteLater()

    def _init_loading_overlay(self) -> None:
        self._loading_overlay = QWidget(self)
        self._loading_overlay.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )
        self._loading_overlay.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._loading_overlay.setStyleSheet(
            "background-color: rgba(0, 0, 0, 60); border-radius: 8px;"
        )
        layout = QHBoxLayout(self._loading_overlay)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(0)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._loading_indicator = IndeterminateProgressRing(self._loading_overlay)
        self._loading_indicator.setFixedSize(28, 28)
        layout.addWidget(self._loading_indicator)

        self._loading_overlay.hide()

    def _show_loading_overlay(self) -> None:
        self._loading_overlay.setGeometry(self.viewport().geometry())
        self._loading_overlay.show()
        self._loading_indicator.start()

    def _hide_loading_overlay(self) -> None:
        self._loading_overlay.hide()
        self._loading_indicator.stop()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "_loading_overlay"):
            self._loading_overlay.setGeometry(self.viewport().geometry())

    def _on_task_checkbox_changed(self, target, task_id: str, is_checked: bool):
        widget = self._task_widgets.get(task_id)
        if widget is None or widget.target != target:
            return
        try:
            if self._editable and self.rows.set_checked(target, [task_id], is_checked):
                return
        except (OSError, RuntimeError, TypeError, ValueError):
            logger.exception("Failed to update task selection")
        widget.checkbox.blockSignals(True)
        try:
            widget.checkbox.setChecked(widget.task.is_checked)
        finally:
            widget.checkbox.blockSignals(False)

    def select_all(self):
        self._enqueue_bulk_toggle(True)

    def deselect_all(self):
        self._enqueue_bulk_toggle(False)

    def _cancel_bulk_toggle(self):
        self._bulk_toggle_timer.stop()
        self._bulk_toggle_queue.clear()

    def _enqueue_bulk_toggle(self, checked: bool):
        if not self._editable or not self.rows.current or self._loading_tasks:
            return
        self._bulk_target = self.rows.target
        self._bulk_checked = checked
        self._bulk_toggle_queue = [
            key
            for key, widget in self._task_widgets.items()
            if widget.checkbox.isEnabled()
        ]
        self._bulk_toggle_timer.start(10)

    def _process_bulk_toggle_step(self):
        ids, self._bulk_toggle_queue = self._bulk_toggle_queue, []
        if (
            self._editable
            and ids
            and self.rows.current
            and not self.rows.set_checked(self._bulk_target, ids, self._bulk_checked)
        ):
            signalBus.info_bar_requested.emit(
                "warning", self.tr("Failed to save task selection")
            )

    def _bind_statuses(self):
        if self._runtime_events is not None:
            self._cancel_bulk_toggle()
        events = self.service_coordinator.runtime.events
        if self._runtime_events is events:
            return
        if self._runtime_events is not None:
            self._runtime_events.task_status_changed.disconnect(
                self._on_task_status_changed
            )
        self._runtime_events = events
        events.task_status_changed.connect(self._on_task_status_changed)

    def _on_task_status_changed(self, task_id: str, _status: str):
        widget = self._task_widgets.get(task_id)
        if widget and self.rows.current:
            widget.update_status(
                self.service_coordinator.runtime.task_status(task_id) or ""
            )


class ConfigListWidget(BaseListWidget):
    """配置拖拽列表组件：只支持添加/删除配置项，无复选框"""

    _CONFIG_ITEM_HEIGHT = 44

    def __init__(self, service_coordinator: ServiceCoordinator, parent=None):
        self._permissions = None
        super().__init__(service_coordinator, parent)
        self.configs = ConfigListViewModel(
            service_coordinator.configs,
            activate=service_coordinator.select_config,
            state=service_coordinator.get_runtime_state,
            add=service_coordinator.create_config,
            remove=service_coordinator.delete_config,
        )
        self.item_selected.connect(self._on_item_selected_to_service)

        self.service_coordinator.view_signals.config_added.connect(self.add_config)
        self.service_coordinator.view_signals.config_removed.connect(self.remove_config)
        self.service_coordinator.view_signals.config_changed.connect(
            self._on_config_changed
        )
        self.service_coordinator.view_signals.runtime_state_changed.connect(
            self._on_runtime_state_changed
        )
        self.update_list()

    def render_permissions(self, state):
        self._permissions = state
        for i in range(self.count()):
            item = self.item(i)
            self._apply_permissions(item, self.itemWidget(item))

    def _apply_permissions(self, item, widget):
        if self._permissions is None or not isinstance(widget, ConfigListItem):
            return
        allowed = self._permissions.can_select(widget.item.item_id)
        widget.set_locked(not self._permissions.can_manage_configs)
        flags = item.flags()
        if allowed:
            flags |= Qt.ItemFlag.ItemIsSelectable
        else:
            flags &= ~Qt.ItemFlag.ItemIsSelectable
        if flags != item.flags():
            with QSignalBlocker(self):
                item.setFlags(flags)

    def _on_item_selected_to_service(self, item_id: str):
        if not self.configs.select(item_id, self._permissions):
            self._select_config_by_id(self.configs.current)
            if self._permissions is None or self._permissions.can_select(item_id):
                signalBus.info_bar_requested.emit(
                    "warning", self.tr("Failed to switch configuration")
                )

    def update_list(self):
        with QSignalBlocker(self):
            self.clear()
            for row in self.configs.rows():
                self._add_config_to_list(row)
        self._select_config_by_id(self.configs.current)

    def _add_config_to_list(self, row):
        item = QListWidgetItem()
        item.setSizeHint(QSize(0, self._CONFIG_ITEM_HEIGHT))
        widget = ConfigListItem(row)
        widget.rename_requested.connect(self._rename)
        widget.share_requested.connect(self._share)
        self.addItem(item)
        self.setItemWidget(item, widget)
        self._apply_permissions(item, widget)

    def _rename(self, key, name):
        row = self.configs.rename(key, name)
        if not row:
            signalBus.info_bar_requested.emit(
                "warning", self.tr("Failed to rename configuration")
            )
            return
        for i in range(self.count()):
            widget = self.itemWidget(self.item(i))
            if widget.item.item_id == key:
                widget.render(row)
                break

    def _share(self, key):
        try:
            code = self.configs.share(key)
        except (OSError, RuntimeError, TypeError, ValueError):
            signalBus.info_bar_requested.emit(
                "error", self.tr("Failed to encode config for sharing.")
            )
            return
        QGuiApplication.clipboard().setText(code)
        signalBus.info_bar_requested.emit(
            "success", self.tr("Config copied to clipboard.")
        )

    def _on_runtime_state_changed(self, config_id: str, state: str) -> None:
        for i in range(self.count()):
            item = self.item(i)
            widget = self.itemWidget(item)
            if isinstance(widget, ConfigListItem) and widget.item.item_id == config_id:
                widget.set_runtime_state(state)
                break

    def _select_config_by_id(self, config_id: str):
        """根据配置ID选中对应的列表项"""
        for i in range(self.count()):
            item = self.item(i)
            widget = self.itemWidget(item)
            if isinstance(widget, ConfigListItem) and widget.item.item_id == config_id:
                with QSignalBlocker(self):
                    self.setCurrentRow(i)
                self.updateSelectedRows()
                break

    def _on_config_changed(self, config_id: str):
        """服务层配置切换时同步高亮配置项。"""
        self._select_config_by_id(self.configs.current)
        signalBus.title_changed.emit()

    def add_config(self, config: ConfigItem):
        """添加配置项到列表"""
        self._add_config_to_list(self.configs.row(config.item_id, config.name))
        # 新增时尝试选中它，保持UI当前配置与服务一致
        self._select_config_by_id(config.item_id)

    def remove_config(self, config_id: str):
        """移除配置项"""
        for i in range(self.count()):
            item = self.item(i)
            widget = self.itemWidget(item)
            if isinstance(widget, ConfigListItem) and widget.item.item_id == config_id:
                with QSignalBlocker(self):
                    self.takeItem(i)
                widget.deleteLater()
                self._select_config_by_id(self.configs.current)
                break

    def set_current_config(self, config_id: str):
        """设置当前选中配置项"""
        self.select_item(config_id)
