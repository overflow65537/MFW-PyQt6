from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QDialog
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import PrimaryPushSettingCard, SettingCardGroup, SwitchSettingCard

from app.common.config import cfg
from app.view.setting_interface.widget.notice_type import (
    DingTalkNoticeType,
    GotifyNoticeType,
    LarkNoticeType,
    NoticeTimingDialog,
    OneBotNoticeType,
    QYWXNoticeType,
    SMTPNoticeType,
    WebhookNoticeType,
    WxPusherNoticeType,
)


class NotificationSettings(SettingCardGroup):
    def __init__(self, parent=None):
        super().__init__(
            QCoreApplication.translate("SettingInterface", "Notice"), parent
        )
        self.channels = {}
        for title, flag, dialog, enabled, disabled in (
            (
                QCoreApplication.translate("SettingInterface", "DingTalk"),
                cfg.Notice_DingTalk_status,
                DingTalkNoticeType,
                QCoreApplication.translate(
                    "SettingInterface", "DingTalk Notification Enabled"
                ),
                QCoreApplication.translate(
                    "SettingInterface", "DingTalk Notification Disabled"
                ),
            ),
            (
                QCoreApplication.translate("SettingInterface", "Lark"),
                cfg.Notice_Lark_status,
                LarkNoticeType,
                QCoreApplication.translate(
                    "SettingInterface", "Lark Notification Enabled"
                ),
                QCoreApplication.translate(
                    "SettingInterface", "Lark Notification Disabled"
                ),
            ),
            (
                QCoreApplication.translate("SettingInterface", "SMTP"),
                cfg.Notice_SMTP_status,
                SMTPNoticeType,
                QCoreApplication.translate(
                    "SettingInterface", "SMTP Notification Enabled"
                ),
                QCoreApplication.translate(
                    "SettingInterface", "SMTP Notification Disabled"
                ),
            ),
            (
                QCoreApplication.translate("SettingInterface", "WxPusher"),
                cfg.Notice_WxPusher_status,
                WxPusherNoticeType,
                QCoreApplication.translate(
                    "SettingInterface", "WxPusher Notification Enabled"
                ),
                QCoreApplication.translate(
                    "SettingInterface", "WxPusher Notification Disabled"
                ),
            ),
            (
                QCoreApplication.translate("SettingInterface", "QYWX"),
                cfg.Notice_QYWX_status,
                QYWXNoticeType,
                QCoreApplication.translate(
                    "SettingInterface", "QYWX Notification Enabled"
                ),
                QCoreApplication.translate(
                    "SettingInterface", "QYWX Notification Disabled"
                ),
            ),
            (
                QCoreApplication.translate("SettingInterface", "Gotify"),
                cfg.Notice_Gotify_status,
                GotifyNoticeType,
                QCoreApplication.translate(
                    "SettingInterface", "Gotify Notification Enabled"
                ),
                QCoreApplication.translate(
                    "SettingInterface", "Gotify Notification Disabled"
                ),
            ),
            (
                QCoreApplication.translate("SettingInterface", "Webhook"),
                cfg.Notice_Webhook_status,
                WebhookNoticeType,
                QCoreApplication.translate(
                    "SettingInterface", "Webhook Notification Enabled"
                ),
                QCoreApplication.translate(
                    "SettingInterface", "Webhook Notification Disabled"
                ),
            ),
            (
                QCoreApplication.translate("SettingInterface", "OneBot"),
                cfg.Notice_OneBot_status,
                OneBotNoticeType,
                QCoreApplication.translate(
                    "SettingInterface", "OneBot Notification Enabled"
                ),
                QCoreApplication.translate(
                    "SettingInterface", "OneBot Notification Disabled"
                ),
            ),
        ):
            self._add_channel(title, flag, dialog, enabled, disabled)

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

    def _add_channel(self, title, flag, dialog_type, enabled, disabled):
        def text():
            return enabled if cfg.get(flag) else disabled

        def edit():
            dialog = dialog_type(self.window())
            try:
                if dialog.exec() == QDialog.DialogCode.Accepted:
                    card.setContent(text())
            finally:
                dialog.deleteLater()

        card = PrimaryPushSettingCard(
            text=QCoreApplication.translate("SettingInterface", "Modify"),
            icon=FIF.SEND,
            title=title,
            content=text(),
            parent=self,
        )
        card.clicked.connect(edit)
        self.channels[flag] = card
        self.addSettingCard(card)

    def _timing(self):
        dialog = NoticeTimingDialog(self.window())
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
