from time import monotonic

from PySide6.QtCore import (
    QPoint,
    QRectF,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListWidgetItem,
    QWidget,
)
from qfluentwidgets import ListWidget, qconfig

from app.common.constants import _CONTROLLER_, _RESOURCE_
from app.common.signal_bus import signalBus
from app.core.item import ConfigItem, TaskItem
from app.desktop.coordinator import ServiceCoordinator
from app.presentation.task.config_list import ConfigListViewModel
from app.presentation.task.task_list import TaskListViewModel, TaskRow
from app.utils.logger import logger
from app.view.task_interface.components.list_item import ConfigListItem, TaskListItem
from app.widget.loading import LoadingFeedback
from app.widget.motion import Transition
from app.widget.visual import accent, alpha


class BaseListWidget(ListWidget):
    """基础列表组件，所有子类通用拖拽功能"""

    item_selected = Signal(str)  # 列表项选择信号
    _WHEEL_SCROLL_FACTOR = 0.35  # 鼠标滚轮滚动缩放，越小越慢
    _SCROLL_SINGLE_STEP = 8

    def __init__(self, service_coordinator: ServiceCoordinator, parent=None):
        super().__init__(parent)
        self.service_coordinator = service_coordinator
        self._hover = Transition(self)
        self._last_hover = -1
        qconfig.themeColorChanged.connect(self._refresh_color)
        qconfig.themeChanged.connect(self._refresh_color)
        self._refresh_color()
        # 调低滚动步幅，避免一次滚动移动过多
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(self._SCROLL_SINGLE_STEP)
        self.currentItemChanged.connect(self._on_item_selected)
        # Qt tracks selected items across inserts and removals. The Fluent
        # delegate caches row numbers and needs to follow the same changes.
        self.model().rowsInserted.connect(self.updateSelectedRows)
        self.model().rowsRemoved.connect(self.updateSelectedRows)
        self.model().rowsMoved.connect(self.updateSelectedRows)

    def _refresh_color(self):
        ink = accent()
        self.setCheckedColor(ink, ink)
        self.viewport().update()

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
        self._setHoverRow(row)

    def _setHoverRow(self, row):
        if self.delegate.hoverRow == row:
            return
        self._last_hover = self.delegate.hoverRow
        super()._setHoverRow(row)
        self._hover.to(1, start=0)

    def paintEvent(self, event):
        super().paintEvent(event)
        ink = accent()
        with QPainter(self.viewport()) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            for row in {self.currentRow(), self.delegate.hoverRow, self._last_hover}:
                if row < 0 or row >= self.count():
                    continue
                item = self.item(row)
                if not self.itemWidget(item):
                    continue
                rect = QRectF(self.visualItemRect(item)).adjusted(1, 2, -1, -2)
                selected = item.isSelected()
                hover = (
                    self._hover.value
                    if row == self.delegate.hoverRow
                    else (1 - self._hover.value if row == self._last_hover else 0)
                )
                if not selected and not hover:
                    continue
                # Fluent already darkens/lightens hovered selections. Avoid
                # stacking two tints behind the small option summary.
                painter.setBrush(alpha(ink, 0.04 if selected else 0.035 * hover))
                if self.hasFocus() and selected:
                    painter.setPen(QPen(ink, 1.5))
                else:
                    painter.setPen(alpha(ink, 0.2 * selected))
                painter.drawRoundedRect(rect, 6, 6)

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
    _BATCH_SECONDS = 0.005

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

        self._loading = LoadingFeedback(self)
        self._highlight = Transition(self)
        self._changed_rows = set()
        self._request_started = None
        self._selection = None
        self._pending_restore_item_id: str | None = None
        self._list_render_generation: int = 0
        # 刷新渲染期间抑制选中通知，避免中途落到 resource 再被 restore 拉回
        self._task_widgets: dict[str, TaskListItem] = {}
        self._pending_tasks: dict[int, TaskRow] = {}
        self._loading_tasks = False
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

        self.update_list()

    def set_editable(self, enabled: bool, can_start: bool = True) -> None:
        """切换配置后按批次创建的新行也必须遵守当前的编辑状态。"""
        self._editable = enabled
        self._can_start = can_start
        self.setDragEnabled(enabled and not self._loading_tasks)
        self.setAcceptDrops(enabled and not self._loading_tasks)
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
        if item_id in self._task_widgets and self.rows.current:
            self._pending_restore_item_id = None
            self.rows.select(item_id)

    def _on_task_opened(self, item):
        """仅响应用户点击和键盘选择，恢复高亮或勾选任务不算查看。"""
        if item is None:
            return
        widget = self.itemWidget(item)
        if (
            self.rows.current
            and isinstance(widget, TaskListItem)
            and widget.task.unread_options
        ):
            self.task_opened.emit(widget.task.item_id)

    def keyPressEvent(self, e):
        previous = self.currentItem()
        super().keyPressEvent(e)
        if self.currentItem() != previous or e.key() in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            self._on_task_opened(self.currentItem())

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
        if self._loading_tasks or not self.rows.current or not self._editable:
            event.ignore()
            return
        previous_tasks = self._collect_task_items()
        previous_order = [task.item_id for task in previous_tasks]
        protected = self._protected_positions(previous_tasks)

        self._stop_drag_scroll()
        self._is_dragging = False

        if self._is_drop_target_protected(event.pos(), protected):
            event.ignore()
            return

        super().dropEvent(event)
        self._handle_drop_result(previous_tasks, previous_order, protected, event)

    def _handle_drop_result(
        self,
        previous_tasks: list[TaskRow],
        previous_order: list[str],
        protected: dict[int, str],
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
        self._highlight_rows(
            i
            for i, (before, after) in enumerate(zip(previous_order, current_order))
            if before != after
        )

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

    def selection_committed(self, target, started):
        # Config changes are delivered on the next event loop turn.
        self._selection = (target, started)

    def _on_config_changed(self, config_id: str) -> None:
        self._pending_restore_item_id = None
        request, self._selection = self._selection, None
        started = (
            request[1] if request and request[0] == self.rows.tasks.target else None
        )
        self.update_list(started=started)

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

    def update_list(self, *, started=None):
        """Reserve the final row heights, then build real widgets in short batches."""
        self._cancel_bulk_toggle()
        self._stop_drag_scroll()
        self._loading.end()
        self._highlight.to(0, start=0)
        self._changed_rows.clear()
        self._list_render_generation += 1
        self._request_started = monotonic() if started is None else started
        tasks = self.rows.load()
        self._pending_tasks = dict(enumerate(tasks))
        self._loading_tasks = bool(tasks)
        with QSignalBlocker(self):
            self.clear()
            self.setCurrentRow(-1)
            self._task_widgets.clear()
            for _ in tasks:
                item = QListWidgetItem()
                item.setSizeHint(QSize(0, self._TASK_ITEM_HEIGHT))
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                self.addItem(item)
        self.set_editable(self._editable, self._can_start)
        if self._loading_tasks:
            self._queue_batch(self._list_render_generation)
        else:
            self._restore_pending_selection()

    def _restore_pending_selection(self):
        """Preserve resource/controller selection without reopening an existing form."""
        key, self._pending_restore_item_id = self._pending_restore_item_id, None
        self._loading_tasks = False
        self._loading.end()
        self.setDragEnabled(self._editable)
        self.setAcceptDrops(self._editable)
        if not key or key not in self._task_widgets:
            return
        if self.service_coordinator.options.current_task_id == key:
            with QSignalBlocker(self):
                self.select_item(key)
        else:
            self.select_item(key)

    def _visible_rows(self):
        view = self.viewport()
        if not view.isVisible():
            return range(0)
        first = max(0, self.indexAt(QPoint(1, 0)).row())
        last = self.indexAt(QPoint(1, view.height() - 1)).row()
        return range(first, last + 1 if last >= first else self.count())

    def _queue_batch(self, generation):
        waiting = any(i in self._pending_tasks for i in self._visible_rows())
        if waiting and self._loading.started is None:
            self._loading.begin(self._request_started)
        elif not waiting:
            self._loading.end()
        QTimer.singleShot(0, self, lambda: self._render_pending_task(generation))

    def _render_pending_task(self, generation: int):
        if generation != self._list_render_generation or not self.rows.current:
            return
        deadline = monotonic() + self._BATCH_SECONDS
        visible = iter(self._visible_rows())
        with QSignalBlocker(self):
            while self._pending_tasks:
                index = next((i for i in visible if i in self._pending_tasks), None)
                if index is None:
                    index = next(iter(self._pending_tasks))
                task = self._pending_tasks.pop(index)
                self._render_task_at_index(index, task)
                if monotonic() >= deadline:
                    break
        if self._pending_tasks:
            self._queue_batch(generation)
        else:
            self._restore_pending_selection()

    def _render_task_at_index(self, index: int, task: TaskRow):
        list_item = self.item(index)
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
            task_widget.update_status(status, animate=False)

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
            widget.apply_row(task)
            self._apply_row_editability(widget)
        elif self._loading_tasks:
            for index, row in self._pending_tasks.items():
                if row.item_id == key:
                    self._pending_tasks[index] = task
                    return
            self.update_list()
        else:
            self.rows.refresh_order()
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, self._TASK_ITEM_HEIGHT))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsDragEnabled)
            widget = self._make_row(task)
            self._apply_row_editability(widget)
            self.insertItem(self.rows.visible_ids.index(key), item)
            self.setItemWidget(item, widget)
            self._task_widgets[key] = widget
            self._highlight_rows([self.row(item)])

    def remove_task(self, task_id: str):
        if not self.rows.current:
            return
        if self._loading_tasks:
            self.update_list()
            return
        self.rows.refresh_order()
        index = self._find_row_by_task_id(task_id)
        if index >= 0:
            widget = self._task_widgets.pop(task_id)
            self.takeItem(index)
            widget.deleteLater()
            self._highlight_rows([min(index, self.count() - 1)])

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

    def _highlight_rows(self, changed):
        # Do not move live children over another row's hit area during a drop.
        self._changed_rows = set(changed).intersection(self._visible_rows())
        if self._changed_rows:
            self._highlight.to(0, 180, start=1)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._highlight.value and not self._loading.showing:
            return
        with QPainter(self.viewport()) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            brush = self._loading.brush(QRectF(self.viewport().rect()))
            for i in self._visible_rows():
                rect = QRectF(self.visualItemRect(self.item(i))).adjusted(1, 2, -1, -2)
                if self._highlight.value and i in self._changed_rows:
                    painter.setPen(QPen(alpha(accent(), self._highlight.value), 1.5))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 5, 5)
                    painter.setPen(Qt.PenStyle.NoPen)
                task = self._pending_tasks.get(i)
                if not (task and self._loading.showing):
                    continue
                painter.setBrush(brush)
                cy = rect.center().y()
                painter.drawRoundedRect(QRectF(13, cy - 10, 20, 20), 5, 5)
                start = 82 if task.icon else 52
                available = max(0, rect.width() - start - 44)
                if task.icon:
                    painter.drawRoundedRect(QRectF(47, cy - 11, 22, 22), 6, 6)
                y = cy - (12 if task.summary else 5)
                painter.drawRoundedRect(QRectF(start, y, available * 0.65, 10), 4, 4)
                if task.summary:
                    painter.drawRoundedRect(
                        QRectF(start, cy + 5, available * 0.4, 7), 3, 3
                    )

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
            and self._bulk_target is not None
            and not self.rows.set_checked(self._bulk_target, ids, self._bulk_checked)
        ):
            signalBus.info_bar_requested.emit(
                "warning", self.tr("Failed to save task selection")
            )

    def _bind_statuses(self):
        if self._runtime_events is not None:
            self._cancel_bulk_toggle()
            self._loading.end()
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
    selection_committed = Signal(object, float)
    switching = Signal(bool)

    def __init__(self, service_coordinator: ServiceCoordinator, parent=None):
        self._permissions = None
        self._switch = None
        super().__init__(service_coordinator, parent)
        self.configs = ConfigListViewModel(
            service_coordinator.configs,
            activate=self._request_switch,
            state=service_coordinator.get_runtime_state,
            add=service_coordinator.create_config,
            remove=service_coordinator.delete_config,
        )
        self.item_selected.connect(self._on_item_selected_to_service)

        self.service_coordinator.view_signals.config_added.connect(self.add_config)
        self.service_coordinator.view_signals.config_removed.connect(self.remove_config)
        self.service_coordinator.view_signals.bundle_refreshed.connect(
            self._cancel_switch
        )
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
        if item_id == self.configs.current:
            self._cancel_switch()
            return
        if not self.configs.select(item_id, self._permissions):
            self._cancel_switch()
            self._select_config_by_id(self.configs.current)
            if self._permissions is None or self._permissions.can_select(item_id):
                signalBus.info_bar_requested.emit(
                    "warning", self.tr("Failed to switch configuration")
                )

    def _request_switch(self, key):
        self._switch_started = monotonic()
        self._switch = self.service_coordinator.request_config_switch(
            key, self._finish_switch
        )
        self.switching.emit(True)
        return True

    @Slot()
    def _cancel_switch(self):
        if self._switch is not None:
            self._switch = None
            self._select_config_by_id(self.configs.current)
            self.switching.emit(False)

    @Slot(object)
    def _finish_switch(self, request):
        if request is not self._switch:
            return
        allowed = self._permissions is None or self._permissions.can_select(request.key)
        self._switch = None
        if allowed and self.service_coordinator.commit_config_switch(request):
            self.selection_committed.emit(
                self.service_coordinator.tasks.target, self._switch_started
            )
        else:
            self._select_config_by_id(self.configs.current)
            if allowed and request.source == self.service_coordinator.tasks.target:
                signalBus.info_bar_requested.emit(
                    "warning", self.tr("Failed to switch configuration")
                )
        self.switching.emit(False)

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
            if isinstance(widget, ConfigListItem) and widget.item.item_id == key:
                widget.apply_row(row)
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
        if (
            self._switch is None
            or self._switch.source != self.service_coordinator.tasks.target
        ):
            self._cancel_switch()
            self._select_config_by_id(self.configs.current)
        signalBus.title_changed.emit()

    def add_config(self, config: ConfigItem):
        """添加配置项到列表"""
        self._add_config_to_list(self.configs.row(config.item_id, config.name))
        # 新增时尝试选中它，保持UI当前配置与服务一致
        self._select_config_by_id(config.item_id)

    def remove_config(self, config_id: str):
        """移除配置项"""
        if self._switch is not None and self._switch.key == config_id:
            self._cancel_switch()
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
