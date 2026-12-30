"""Route desktop messages and own the lifetime of resource confirmations."""

from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtWidgets import QDialog
from qfluentwidgets import InfoBar, InfoBarPosition, MessageBox

from app.common.signal_bus import signalBus
from app.utils.logger import logger
from app.widget.resource_run_confirm_dialog import ResourceRunConfirmDialog


class WindowPrompts(QObject):
    def __init__(self, window, runtime, signals, tray):
        super().__init__(window)
        self.window = window
        self.runtime = runtime
        self.tray = tray
        self._closed = False
        self._dialogs = {}
        self._trust = None
        signals.runtime_message.connect(self.display)
        signalBus.info_bar_requested.connect(self.show_info_bar)
        signalBus.focus_modal.connect(self.modal)
        runtime.set_confirmation_handler(self.confirm)

    def show_pending(self, pending):
        if pending:
            level, message = pending
            self.show_info_bar(level, self._translate_config_error(message))

    @Slot(str, str, str)
    def display(self, config_id, channel, message):
        if self._closed:
            return
        if channel == "title":
            if config_id == self.runtime.config_id:
                self.window.setWindowTitle(message)
            return
        text = f"[{config_id}] {message}"
        if channel == "toast":
            self._on_focus_toast(text)
        elif channel == "notification":
            self._on_focus_notification(text)
        elif channel in {"dialog", "modal"}:
            self._dialog(text, modal=channel == "modal")
        else:
            self.show_info_bar(channel, text)

    @Slot(str)
    def modal(self, text):
        if not self._closed:
            self._dialog(text, modal=True)

    def _dialog(self, text, *, modal):
        key = (text, modal)
        if key in self._dialogs:
            self._dialogs[key].raise_()
            return
        title = self.tr("Confirm") if modal else self.tr("Info")
        dialog = MessageBox(title, text, self.window)
        self._dialogs[key] = dialog
        dialog.cancelButton.hide()
        dialog.finished.connect(self._release_dialog)
        dialog.setModal(modal)
        dialog.show()

    def _release_dialog(self):
        dialog = self.sender()
        for key, active in tuple(self._dialogs.items()):
            if active is dialog:
                del self._dialogs[key]
                dialog.deleteLater()
                break

    def confirm(self, payload):
        """InstanceManager serializes these and verifies all three IDs on answer."""
        identity = {key: payload[key] for key in ("config_id", "run_id", "request_id")}
        if self._closed:
            self.runtime.submit_resource_run_confirmation(identity, False)
            return None
        if self._trust:
            current, dialog = self._trust
            if identity == current:
                return lambda: self._release_trust(dialog)
            self._release_trust(dialog)
        dialog = ResourceRunConfirmDialog(
            self.window,
            config_id=identity["config_id"],
            resource_name=str(payload.get("name") or ""),
            contact=str(payload.get("contact") or ""),
            github=str(payload.get("github") or ""),
            github_owner=str(payload.get("github_owner") or ""),
            github_repo=str(payload.get("github_repo") or ""),
        )
        self._trust = identity, dialog
        dialog.finished.connect(self._answered)
        dialog.open()
        return lambda: self._release_trust(dialog)

    @Slot(int)
    def _answered(self, code):
        if self._trust and self.sender() is self._trust[1]:
            identity, dialog = self._trust
            self._release_trust(dialog)
            self.runtime.submit_resource_run_confirmation(
                identity, code == QDialog.DialogCode.Accepted
            )

    def _release_trust(self, dialog):
        if self._trust and self._trust[1] is dialog:
            self._trust = None
            dialog.hide()
            dialog.deleteLater()

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        self.runtime.set_confirmation_handler(None)
        if self._trust:
            identity, dialog = self._trust
            self._release_trust(dialog)
            self.runtime.submit_resource_run_confirmation(identity, False)
        for dialog in self._dialogs.values():
            dialog.hide()
            dialog.deleteLater()
        self._dialogs.clear()

    def _translate_config_error(self, message: str) -> str:
        """翻译配置错误消息

        Args:
            message: 英文错误消息

        Returns:
            str: 翻译后的消息
        """
        if "Config load failed, automatically reset to default" in message:
            if "Backup of corrupted config file completed" in message:
                # 提取错误详情
                if "Error details:" in message:
                    error_detail = message.split("Error details:")[-1].strip()
                    base_msg = self.tr(
                        "Config load failed, automatically reset to default. Backup of corrupted config file completed. Error details:"
                    )
                    return f"{base_msg} {error_detail}"
                return self.tr(
                    "Config load failed, automatically reset to default. Backup of corrupted config file completed."
                )
            elif "Failed to backup corrupted config file" in message:
                # 提取错误详情
                if "Error details:" in message:
                    error_detail = message.split("Error details:")[-1].strip()
                    base_msg = self.tr(
                        "Config load failed, automatically reset to default. Failed to backup corrupted config file. Error details:"
                    )
                    return f"{base_msg} {error_detail}"
                return self.tr(
                    "Config load failed, automatically reset to default. Failed to backup corrupted config file."
                )
        elif "Config load failed and error occurred while resetting config" in message:
            error_detail = message.split(":")[-1].strip() if ":" in message else ""
            if error_detail:
                base_msg = self.tr(
                    "Config load failed and error occurred while resetting config:"
                )
                return f"{base_msg} {error_detail}"
            return self.tr(
                "Config load failed and error occurred while resetting config."
            )
        return message

    def show_info_bar(self, level: str, message: str, position: int | None = None):
        """根据等级显示 InfoBar 提示。"""
        if self._closed:
            return
        level_name = (level or "").lower()
        show_method = {
            "success": InfoBar.success,
            "info": InfoBar.info,
            "warning": InfoBar.warning,
            "error": InfoBar.error,
        }.get(level_name, InfoBar.info)
        level_title = {
            "info": self.tr("Info"),
            "warning": self.tr("Warning"),
            "error": self.tr("Error"),
        }.get(level_name, self.tr("Info"))

        if position is None:
            position = InfoBarPosition.TOP_RIGHT.value

        show_method(
            title=level_title,
            content=message,
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition(position),
            duration=(
                -1
                if level_name == "error"
                else self._calculate_info_bar_duration(message)
            ),
            parent=self.window,
        )
        logger.info(f" 显示 InfoBar 提示：{message}")

    def _calculate_info_bar_duration(self, message: str) -> int:
        """根据消息长度计算 InfoBar 显示时长，最少 1.5s。"""
        if not message:
            return 1500
        duration = len(message) * 150
        return max(1500, duration)

    def _on_focus_toast(self, message: str):
        """处理 focus toast 渠道：应用内轻提示，短暂浮现后自动消失"""
        InfoBar.info(
            title="",
            content=message,
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP_RIGHT,
            duration=self._calculate_info_bar_duration(message),
            parent=self.window,
        )

    def _on_focus_notification(self, message: str):
        """处理 focus notification 渠道：推送到 OS 通知中心"""
        if not self.tray.notify(message):
            self._on_focus_toast(message)
