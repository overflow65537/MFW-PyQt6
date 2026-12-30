"""Signals are local to the desktop process."""

from PySide6.QtCore import QObject, Signal, Slot


class EditorSignals(QObject):
    """桌面编辑器内部信号。"""

    # 配置相关信号 (多数使用 object 以传递 dataclass 对象)
    config_changed = Signal(str)  # 配置ID
    editor_error = Signal(str)

    # 任务相关信号
    tasks_loaded = Signal(object)  # List[TaskItem]
    task_updated = Signal(object)  # TaskItem
    task_removed = Signal(str)

    # 选项相关信号
    options_loaded = Signal()  # 选项加载完成信号，不携带数据
    option_updated = Signal(object)  # 选项更新(dict)


class ViewSignalBus(QObject):
    """由 ServiceCoordinator 暴露给 View 的单向域事件总线。"""

    task_modified = Signal(object)  # TaskItem
    task_removed = Signal(str)  # task_id
    config_added = Signal(object)  # ConfigItem
    config_removed = Signal(str)  # config_id
    config_changed = Signal(str)
    # Synchronous invalidation before a queued editor repaint can run.
    active_runtime_changed = Signal(str)
    mode_changed = Signal()
    runtime_state_changed = Signal(str, str)  # config_id, runtime state
    options_loaded = Signal()
    option_updated = Signal(object)
    schedules_changed = Signal(list)


    @Slot()
    def notify_mode_changed(self):
        self.mode_changed.emit()


class RuntimeSignals(QObject):
    """桌面端单配置的展示信号。"""

    callback = Signal(dict)
    log_output = Signal(str, str)
    set_window_title = Signal(str)
    task_status_changed = Signal(str, str)
    task_flow_finished = Signal(dict)
    log_clear_requested = Signal()
    info_bar_requested = Signal(str, str)
    focus_toast = Signal(str)
    focus_notification = Signal(str)
    focus_dialog = Signal(str)
    focus_modal = Signal(str)
    monitor_recognition_roi = Signal(dict)
    # 控制器配置不完整时请求主界面遮罩引导；载荷包含当前控制器和资源支持控制器列表
    controller_setup_hint_requested = Signal(dict)
