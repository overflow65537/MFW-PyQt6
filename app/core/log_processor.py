"""
MFW-ChainFlow Assistant
日志处理器 - 将 callback 信号转换为 log_output 信号
作者:overflow65537
"""

from collections.abc import Mapping

from PySide6.QtCore import QObject
from app.core.item import RunnerEvents
from app.core.service.interface_manager import get_interface_manager
from app.common.config import cfg
from app.utils.logger import logger


class CallbackLogProcessor(QObject):
    """
    回调日志处理器
    将 runner callback 信号转换为 runner 事件输出
    在 core 层统一处理日志输出逻辑
    """

    def __init__(self, runner_events: RunnerEvents, parent=None):
        super().__init__(parent)
        self.runner_events = runner_events
        # 连接 callback 信号到处理函数
        self.runner_events.callback.connect(self._on_callback)

    def _on_callback(self, signal: dict):
        """处理 MAA Sink 发送的回调信号并转换为日志输出"""
        if not isinstance(signal, dict):
            return

        signal_name = signal.get("name", "")
        status = signal.get("status", 0)  # 1=Starting, 2=Succeeded, 3=Failed

        # 处理截图测试信号
        if signal_name == "speed_test":
            latency_ms = int(signal.get("details", 0) * 1000)
            level = self._latency_level(latency_ms)
            message = self.tr("screenshot test success, time: ") + f"{latency_ms}ms"
            self.runner_events.log_output.emit(level, message)
            return

        # 处理资源加载信号
        if signal_name == "resource":
            self._handle_resource_signal(status, signal)

        # 处理控制器/模拟器连接信号
        elif signal_name == "controller":
            self._handle_controller_signal(status)

        # 处理任务执行信号
        elif signal_name == "task":
            task = signal.get("task", "")
            self._handle_task_signal(status, task)

        # 处理上下文信息信号（MaaFW focus：content 可能为 $key，需先翻译再替换占位符）
        elif signal_name == "context":
            details = signal.get("details", "")
            if not details:
                return
            details = get_interface_manager().i18n_service.translate_label(details)
            details = self._apply_context_placeholders(details, signal.get("context_meta"))
            display_channels = signal.get("display", ["log"])
            if isinstance(display_channels, str):
                display_channels = [display_channels]
            self._dispatch_display(details, display_channels)

        elif signal_name == "recognition_roi":
            if not cfg.get(cfg.monitor_recognition_roi_enabled):
                return
            self.runner_events.monitor_recognition_roi.emit(signal)

    # 资源加载失败诊断：按顺序展示单条错误里的关键定位字段
    _RESOURCE_ERROR_FIELDS = ("file", "node", "field", "target", "pointer")
    MAX_RESOURCE_ERRORS_TO_SHOW = 3

    def _handle_resource_signal(self, status: int, signal: dict | None = None):
        """处理资源加载信号 - 只输出失败（6.0 起附带结构化 errors 诊断）"""
        # status: 1=Starting, 2=Succeeded, 3=Failed
        if status != 3:
            return
        message = self.tr("Resource Loading Failed")
        self.runner_events.log_output.emit("ERROR", message)
        errors = signal.get("errors") if isinstance(signal, dict) else None
        if not isinstance(errors, list) or not errors:
            return
        logger.debug(
            "资源加载失败诊断: res_id=%s path=%s error_count=%s",
            signal.get("res_id"),
            signal.get("path"),
            len(errors),
        )
        shown = errors[: self.MAX_RESOURCE_ERRORS_TO_SHOW]
        summary = self.tr(
            "Resource loading errors ({} in total, showing first {}):"
        ).format(len(errors), len(shown))
        self.runner_events.log_output.emit("ERROR", summary)
        for index, error in enumerate(shown, start=1):
            self.runner_events.log_output.emit(
                "ERROR", f"{index}. {self._format_resource_error(error)}"
            )

    @classmethod
    def _format_resource_error(cls, error: object) -> str:
        """把单条资源错误压成一行：code + 存在的定位字段。"""
        if not isinstance(error, Mapping):
            return str(error)
        code = error.get("code") or "unknown"
        parts = [str(code)]
        for field_name in cls._RESOURCE_ERROR_FIELDS:
            value = error.get(field_name)
            if value is None or value == "":
                continue
            parts.append(f"{field_name}={value}")
        return " ".join(parts)

    def _handle_controller_signal(self, status: int):
        """处理控制器/模拟器连接信号 - 只输出开始和失败"""
        # status: 1=Starting, 2=Succeeded, 3=Failed
        if status == 1:
            message = self.tr("Controller Started Connect")
            self.runner_events.log_output.emit("INFO", message)
        elif status == 3:
            message = self.tr("Controller Connect Failed")
            self.runner_events.log_output.emit("ERROR", message)

    def _handle_task_signal(self, status: int, task: str):
        """处理任务执行信号 - 输出开始、失败与取消"""
        # status: 1=Starting, 2=Succeeded, 3=Failed, 4=Cancelled
        task_text = task if task else self.tr("Unknown Task")
        # 跳过停止任务信号
        if task_text in ["MaaNS::Tasker::post_stop", "MaaTaskerPostStop"]:
            return
        elif status == 1:
            message = self.tr("Task started execution: ") + task_text
            self.runner_events.log_output.emit("INFO", message)
        elif status == 3:
            message = self.tr("Task execution failed: ") + task_text
            self.runner_events.log_output.emit("ERROR", message)
        elif status == 4:
            message = self.tr("Task execution cancelled: ") + task_text
            self.runner_events.log_output.emit("INFO", message)

    @staticmethod
    def _apply_context_placeholders(message: str, meta: object) -> str:
        """翻译后将 {name}/{task_id}/{list} 替换为 focus 上下文中的实际值。"""
        if not message or not isinstance(meta, dict):
            return message
        result = message
        result = result.replace("{name}", str(meta.get("name", "")))
        result = result.replace("{task_id}", str(meta.get("task_id", "")))
        result = result.replace("{list}", str(meta.get("list", "")))
        return result

    def _dispatch_display(self, message: str, channels: list):
        """
        根据 display 渠道列表分发消息

        :param message: 已翻译/替换占位符后的消息文本
        :param channels: display 渠道列表，如 ["log", "toast"]
        """
        for channel in channels:
            channel = channel.strip().lower() if isinstance(channel, str) else ""
            if channel == "log":
                self.runner_events.log_output.emit("INFO", message)
            elif channel == "toast":
                self.runner_events.focus_toast.emit(message)
            elif channel == "notification":
                self.runner_events.focus_notification.emit(message)
            elif channel == "dialog":
                self.runner_events.focus_dialog.emit(message)
            elif channel == "modal":
                self.runner_events.focus_modal.emit(message)
            else:
                # 未知渠道，默认走日志
                self.runner_events.log_output.emit("INFO", message)

    def _latency_level(self, latency_ms: int) -> str:
        """根据延迟时间确定日志级别"""
        if latency_ms <= 30:
            return "INFO"
        elif latency_ms <= 100:
            return "WARNING"
        elif latency_ms <= 200:
            return "ERROR"
        return "CRITICAL"
