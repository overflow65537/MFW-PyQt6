from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QDialog
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import PrimaryPushSettingCard, SettingCardGroup, SwitchSettingCard

from app.common.config import cfg
from app.utils.notice_settings import CHANNELS
from app.view.setting_interface.widget.notice_type import (
    BaseNoticeType,
    NoticeTimingDialog,
)


class NotificationSettings(SettingCardGroup):
    def __init__(self, parent=None):
        super().__init__(
            QCoreApplication.translate("SettingInterface", "Notice"), parent
        )
        self.channels = {}
        for channel in CHANNELS:
            self._add_channel(channel)

        self.notice_send_screenshot_card = SwitchSettingCard(
            FIF.PHOTO,
            QCoreApplication.translate(
                "SettingInterface", "Attach screenshot to notice"
            ),
            QCoreApplication.translate(
                "SettingInterface",
                "When enabled and a controller is available, supported channels receive a screenshot; unsupported channels send the message body only",
            ),
            cfg.notice_send_screenshot,
            parent=self,
        )
        self.addSettingCard(self.notice_send_screenshot_card)

        # 添加通知时机设置按钮
        self.notice_timing_card = PrimaryPushSettingCard(
            text=QCoreApplication.translate("SettingInterface", "Configure"),
            icon=FIF.SETTING,
            title=QCoreApplication.translate("SettingInterface", "Notification Timing"),
            content=QCoreApplication.translate(
                "SettingInterface", "Configure when to send notifications"
            ),
            parent=self,
        )
        self.addSettingCard(self.notice_timing_card)

        self.notice_timing_card.clicked.connect(self._timing)

    def _add_channel(self, channel):
        def text():
            source = (
                channel.enabled_text
                if cfg.get(channel.status)
                else channel.disabled_text
            )
            return QCoreApplication.translate("SettingInterface", source)

        def edit():
            dialog = BaseNoticeType(self.window(), channel)
            try:
                if dialog.exec() == QDialog.DialogCode.Accepted:
                    card.setContent(text())
            finally:
                dialog.deleteLater()

        card = PrimaryPushSettingCard(
            text=QCoreApplication.translate("SettingInterface", "Modify"),
            icon=FIF.SEND,
            title=QCoreApplication.translate("SettingInterface", channel.name),
            content=text(),
            parent=self,
        )
        card.clicked.connect(edit)
        self.channels[channel.status] = card
        self.addSettingCard(card)

    def _timing(self):
        dialog = NoticeTimingDialog(self.window())
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
