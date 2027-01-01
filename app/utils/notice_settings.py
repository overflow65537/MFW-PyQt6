"""The desktop's channel definitions, credential boundary and saved preferences."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import cast
from urllib.parse import urlsplit

from cryptography.fernet import InvalidToken
from PySide6 import QtCore
from PySide6.QtCore import QCoreApplication
from qfluentwidgets import ConfigItem

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.utils import notice_channels as channels
from app.utils.crypto import crypto_manager
from app.utils.logger import logger
from app.utils.network_error_helper import format_notice_result_message
from app.utils.notice_channels import Code, Values
from app.utils.notice_content import NoticePayload


@dataclass(frozen=True, slots=True)
class Field:
    key: str
    item: ConfigItem
    label: str


@dataclass(frozen=True, slots=True)
class Channel:
    name: str
    status: ConfigItem
    send: Callable[[Values, NoticePayload], Code]
    fields: tuple[Field, ...]
    status_label: str
    enabled_text: str
    disabled_text: str
    images: bool
    token_required: bool


# PySide's stub returns object. The Qt marker returns the source text unchanged.
QT_TRANSLATE_NOOP = cast(Callable[[str, str], str], QtCore.QT_TRANSLATE_NOOP)

# Keep source strings visible to lupdate, resolving them only after Qt installs
# the translator. Every channel has exactly one encrypted field, named "token".
CHANNELS = (
    Channel(
        QT_TRANSLATE_NOOP("SettingInterface", "DingTalk"),
        cfg.Notice_DingTalk_status,
        channels.dingtalk,
        (
            Field(
                "url",
                cfg.Notice_DingTalk_url,
                QT_TRANSLATE_NOOP("DingTalkNoticeType", "DingTalk Webhook URL:"),
            ),
            Field(
                "token",
                cfg.Notice_DingTalk_secret,
                QT_TRANSLATE_NOOP("DingTalkNoticeType", "DingTalk Secret:"),
            ),
        ),
        QT_TRANSLATE_NOOP("DingTalkNoticeType", "DingTalk Status:"),
        QT_TRANSLATE_NOOP("SettingInterface", "DingTalk Notification Enabled"),
        QT_TRANSLATE_NOOP("SettingInterface", "DingTalk Notification Disabled"),
        images=False,
        token_required=False,
    ),
    Channel(
        QT_TRANSLATE_NOOP("SettingInterface", "Lark"),
        cfg.Notice_Lark_status,
        channels.lark,
        (
            Field(
                "url",
                cfg.Notice_Lark_url,
                QT_TRANSLATE_NOOP("LarkNoticeType", "Lark Webhook URL:"),
            ),
            Field(
                "token",
                cfg.Notice_Lark_secret,
                QT_TRANSLATE_NOOP("LarkNoticeType", "Lark App Key:"),
            ),
        ),
        QT_TRANSLATE_NOOP("LarkNoticeType", "Lark Status:"),
        QT_TRANSLATE_NOOP("SettingInterface", "Lark Notification Enabled"),
        QT_TRANSLATE_NOOP("SettingInterface", "Lark Notification Disabled"),
        images=False,
        token_required=False,
    ),
    Channel(
        QT_TRANSLATE_NOOP("SettingInterface", "SMTP"),
        cfg.Notice_SMTP_status,
        channels.smtp,
        (
            Field(
                "host",
                cfg.Notice_SMTP_sever_address,
                QT_TRANSLATE_NOOP("SMTPNoticeType", "Server Address:"),
            ),
            Field(
                "port",
                cfg.Notice_SMTP_sever_port,
                QT_TRANSLATE_NOOP("SMTPNoticeType", "Server Port:"),
            ),
            Field(
                "ssl",
                cfg.Notice_SMTP_used_ssl,
                QT_TRANSLATE_NOOP("SMTPNoticeType", "Use SSL"),
            ),
            Field(
                "user",
                cfg.Notice_SMTP_user_name,
                QT_TRANSLATE_NOOP("SMTPNoticeType", "User Name:"),
            ),
            Field(
                "token",
                cfg.Notice_SMTP_password,
                QT_TRANSLATE_NOOP("SMTPNoticeType", "Password:"),
            ),
            Field(
                "receiver",
                cfg.Notice_SMTP_receive_mail,
                QT_TRANSLATE_NOOP("SMTPNoticeType", "Receive Mail:"),
            ),
        ),
        QT_TRANSLATE_NOOP("SMTPNoticeType", "SMTP Status:"),
        QT_TRANSLATE_NOOP("SettingInterface", "SMTP Notification Enabled"),
        QT_TRANSLATE_NOOP("SettingInterface", "SMTP Notification Disabled"),
        images=True,
        token_required=True,
    ),
    Channel(
        QT_TRANSLATE_NOOP("SettingInterface", "WxPusher"),
        cfg.Notice_WxPusher_status,
        channels.wxpusher,
        (
            Field(
                "token",
                cfg.Notice_WxPusher_SPT_token,
                QT_TRANSLATE_NOOP("WxPusherNoticeType", "WxPusher Spt:"),
            ),
        ),
        QT_TRANSLATE_NOOP("WxPusherNoticeType", "WxPusher Status:"),
        QT_TRANSLATE_NOOP("SettingInterface", "WxPusher Notification Enabled"),
        QT_TRANSLATE_NOOP("SettingInterface", "WxPusher Notification Disabled"),
        images=True,
        token_required=True,
    ),
    Channel(
        QT_TRANSLATE_NOOP("SettingInterface", "QYWX"),
        cfg.Notice_QYWX_status,
        channels.qywx,
        (
            Field(
                "token",
                cfg.Notice_QYWX_key,
                QT_TRANSLATE_NOOP("QYWXNoticeType", "QYWXbot Key:"),
            ),
        ),
        QT_TRANSLATE_NOOP("QYWXNoticeType", "QYWXbot Status:"),
        QT_TRANSLATE_NOOP("SettingInterface", "QYWX Notification Enabled"),
        QT_TRANSLATE_NOOP("SettingInterface", "QYWX Notification Disabled"),
        images=True,
        token_required=True,
    ),
    Channel(
        QT_TRANSLATE_NOOP("SettingInterface", "Gotify"),
        cfg.Notice_Gotify_status,
        channels.gotify,
        (
            Field(
                "url",
                cfg.Notice_Gotify_url,
                QT_TRANSLATE_NOOP("GotifyNoticeType", "Gotify Server URL:"),
            ),
            Field(
                "token",
                cfg.Notice_Gotify_token,
                QT_TRANSLATE_NOOP("GotifyNoticeType", "Gotify App Token:"),
            ),
            Field(
                "priority",
                cfg.Notice_Gotify_priority,
                QT_TRANSLATE_NOOP("GotifyNoticeType", "Notification Priority (0-10):"),
            ),
        ),
        QT_TRANSLATE_NOOP("GotifyNoticeType", "Gotify Status:"),
        QT_TRANSLATE_NOOP("SettingInterface", "Gotify Notification Enabled"),
        QT_TRANSLATE_NOOP("SettingInterface", "Gotify Notification Disabled"),
        images=False,
        token_required=True,
    ),
    Channel(
        QT_TRANSLATE_NOOP("SettingInterface", "Webhook"),
        cfg.Notice_Webhook_status,
        channels.webhook,
        (
            Field(
                "url",
                cfg.Notice_Webhook_url,
                QT_TRANSLATE_NOOP("WebhookNoticeType", "Webhook URL:"),
            ),
            Field(
                "token",
                cfg.Notice_Webhook_token,
                QT_TRANSLATE_NOOP("WebhookNoticeType", "Bearer Token (optional):"),
            ),
        ),
        QT_TRANSLATE_NOOP("WebhookNoticeType", "Webhook Status:"),
        QT_TRANSLATE_NOOP("SettingInterface", "Webhook Notification Enabled"),
        QT_TRANSLATE_NOOP("SettingInterface", "Webhook Notification Disabled"),
        images=True,
        token_required=False,
    ),
    Channel(
        QT_TRANSLATE_NOOP("SettingInterface", "OneBot"),
        cfg.Notice_OneBot_status,
        channels.onebot,
        (
            Field(
                "url",
                cfg.Notice_OneBot_url,
                QT_TRANSLATE_NOOP("OneBotNoticeType", "OneBot HTTP API URL:"),
            ),
            Field(
                "token",
                cfg.Notice_OneBot_token,
                QT_TRANSLATE_NOOP("OneBotNoticeType", "Access Token (optional):"),
            ),
            Field(
                "target_type",
                cfg.Notice_OneBot_target_type,
                QT_TRANSLATE_NOOP("OneBotNoticeType", "Target Type:"),
            ),
            Field(
                "target_id",
                cfg.Notice_OneBot_target_id,
                QT_TRANSLATE_NOOP("OneBotNoticeType", "Target ID:"),
            ),
        ),
        QT_TRANSLATE_NOOP("OneBotNoticeType", "OneBot Status:"),
        QT_TRANSLATE_NOOP("SettingInterface", "OneBot Notification Enabled"),
        QT_TRANSLATE_NOOP("SettingInterface", "OneBot Notification Disabled"),
        images=True,
        token_required=False,
    ),
)


class Timing(Enum):
    WHEN_FLOW_STARTED = (
        cfg.when_flow_started,
        QT_TRANSLATE_NOOP("NoticeTimingDialog", "Notify when task flow starts"),
    )
    WHEN_CONNECT_SUCCESS = (
        cfg.when_connect_success,
        QT_TRANSLATE_NOOP(
            "NoticeTimingDialog", "Notify when device connects successfully"
        ),
    )
    WHEN_CONNECT_FAILED = (
        cfg.when_connect_failed,
        QT_TRANSLATE_NOOP("NoticeTimingDialog", "Notify when device connection fails"),
    )
    WHEN_TASK_SUCCESS = (
        cfg.when_task_success,
        QT_TRANSLATE_NOOP(
            "NoticeTimingDialog", "Notify when task completes successfully"
        ),
    )
    WHEN_TASK_FAILED = (
        cfg.when_task_failed,
        QT_TRANSLATE_NOOP("NoticeTimingDialog", "Notify when task fails"),
    )
    WHEN_POST_TASK = (
        cfg.when_post_task,
        QT_TRANSLATE_NOOP("NoticeTimingDialog", "Notify when task flow completes"),
    )
    WHEN_TASK_TIMEOUT = (
        cfg.when_task_timeout,
        QT_TRANSLATE_NOOP(
            "NoticeTimingDialog", "Notify every hour while a task is running"
        ),
    )

    def __init__(self, item: ConfigItem, label: str):
        self.item = item
        self.label = label


@dataclass(frozen=True, slots=True)
class Destination:
    channel: Channel
    values: Values = field(repr=False)

    def __post_init__(self):
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))


def read_values(channel: Channel) -> dict:
    values = {f.key: cfg.get(f.item) for f in channel.fields}
    if values["token"]:
        try:
            values["token"] = crypto_manager.decrypt_text(values["token"])
        except (InvalidToken, TypeError, ValueError, OSError):
            # None distinguishes a broken secret from an intentionally empty one.
            values["token"] = None
            warn_unreadable(channel)
    return values


def warn_unreadable(channel: Channel):
    signalBus.info_bar_requested.emit(
        "warning",
        QCoreApplication.translate(
            "BaseNoticeType",
            "decrypt notice key failed: {}，please fill in again and save.",
        ).format(channel.name),
    )


def valid_priority(text: str) -> bool:
    text = text.strip()
    return text.isdecimal() and len(text) <= 2 and 0 <= int(text) <= 10


def _validate(channel: Channel, values: Values) -> Code:
    for key, value in values.items():
        if key == "ssl":
            continue
        if not value:
            if key != "token" or channel.token_required:
                return Code.PARAM_EMPTY
            continue
        if not isinstance(value, str):
            return Code.PARAM_INVALID
        if key == "url":
            try:
                url = urlsplit(value)
                if url.scheme not in {"http", "https"} or not url.hostname:
                    return Code.PARAM_INVALID
                if url.port == 0:
                    return Code.PARAM_INVALID
            except ValueError:
                return Code.PARAM_INVALID
            if channel.name == "DingTalk" and not value.startswith(
                "https://oapi.dingtalk.com/robot/"
            ):
                return Code.PARAM_INVALID
            if channel.name == "Lark" and not value.startswith(
                "https://open.feishu.cn/open-apis/bot/"
            ):
                return Code.PARAM_INVALID
        if key == "port" and not (
            value.isdecimal() and len(value) <= 5 and 1 <= int(value) <= 65535
        ):
            return Code.SMTP_PORT_INVALID
        if key == "priority" and not valid_priority(value):
            return Code.PARAM_INVALID
        if key == "target_id" and not (value.isdecimal() and len(value) <= 20):
            return Code.PARAM_INVALID
        if key == "target_type" and value not in {"private", "group"}:
            return Code.PARAM_INVALID
    return Code.SUCCESS


def destination(channel: Channel, values: dict, *, enabled=True) -> Destination | None:
    """Build a detached snapshot for a run or a draft test on the UI thread."""
    normalized = {
        key: value
        if key in {"token", "ssl"}
        else ("" if value is None else str(value).strip())
        for key, value in values.items()
    }
    if "target_type" in normalized:
        normalized["target_type"] = (normalized["target_type"] or "private").lower()
    # Even a damaged legacy entry must be possible to disable.
    code = _validate(channel, normalized) if enabled else Code.SUCCESS
    if code != Code.SUCCESS:
        signalBus.info_bar_requested.emit(
            "warning", format_notice_result_message(channel.name, code)
        )
        return None
    return Destination(channel, normalized)


def enabled_destinations() -> tuple[Destination, ...]:
    targets = []
    for channel in CHANNELS:
        try:
            if not cfg.get(channel.status):
                continue
            values = read_values(channel)
            if values["token"] is None:
                continue
            if target := destination(channel, values):
                targets.append(target)
        except Exception as exc:  # noqa: BLE001 - isolate malformed channels from the run
            logger.warning(
                "Failed to read %s settings (%s)", channel.name, type(exc).__name__
            )
    return tuple(targets)


def save_values(changes: dict) -> None:
    """Batch one confirmation into the existing locked preference save."""
    old = {
        item: value for item, new in changes.items() if (value := cfg.get(item)) != new
    }
    if not old:
        return
    try:
        for item in old:
            cfg.set(item, changes[item], save=False)
        cfg.save()
    except Exception:
        for item, value in old.items():
            cfg.set(item, value, save=False)
        raise


def save_channel(target: Destination, enabled: bool, previous_token: str | None):
    changes: dict[ConfigItem, str | bool] = {target.channel.status: enabled}
    for f in target.channel.fields:
        value = target.values[f.key]
        if f.key == "token":
            if value == previous_token or (previous_token is None and not value):
                continue
            if value and not isinstance(value, str):
                raise TypeError("Expected a text token")
            value = crypto_manager.encrypt_text(value) if value else ""
        changes[f.item] = value
    save_values(changes)
