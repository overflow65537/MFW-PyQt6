#   This file is part of MFW-ChainFlow Assistant.
#
#   Contact: err.overflow@gmail.com
#   Copyright (C) 2024-2025  MFW-ChainFlow Assistant. All rights reserved.

"""将外部网络请求异常归一化为用户可理解的提示文案。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import requests
from PySide6.QtCore import QCoreApplication

from app.utils.network_errors import (
    MIRROR_CODE_TO_CATEGORY,
    NetworkErrorCategory,
    classify_request_exception,
)

TranslateFn = Callable[[str], str]

# pylupdate 将本模块 tr() 源串收集到 .ts 的空 <name /> context，须用相同 context 查找。
_NETWORK_ERROR_I18N_CONTEXT = ""


def network_error_tr(text: str) -> str:
    """翻译网络/更新/通知类 InfoBar 文案（与 i18n .ts 中空 context 一致）。"""
    return QCoreApplication.translate(_NETWORK_ERROR_I18N_CONTEXT, text)


NoticeSource = Literal[
    "dingtalk", "lark", "smtp", "wxpusher", "qywx", "gotify", "webhook", "onebot"
]


@dataclass(frozen=True)
class NetworkErrorInfo:
    category: NetworkErrorCategory
    level: Literal["warning", "error", "info"]
    user_message: str
    tech_tag: str
    log_message: str
    status: Literal["failed", "failed_info"] = "failed"


NOTICE_CHANNEL_LABELS: dict[str, str] = {
    "dingtalk": "DingTalk",
    "lark": "Lark",
    "smtp": "SMTP",
    "wxpusher": "WxPusher",
    "qywx": "WeCom",
    "gotify": "Gotify",
    "webhook": "Webhook",
    "onebot": "OneBot",
}

SEND_FUNC_TO_CHANNEL: dict[str, str] = {
    "dingtalk_send": "dingtalk",
    "lark_send": "lark",
    "SMTP_send": "smtp",
    "WxPusher_send": "wxpusher",
    "QYWX_send": "qywx",
    "gotify_send": "gotify",
    "webhook_send": "webhook",
    "onebot_send": "onebot",
}

_notice_error_context: dict[str, NetworkErrorInfo] = {}


def _default_tr(text: str) -> str:
    return network_error_tr(text)


def _tech_tag_for_category(category: NetworkErrorCategory) -> str:
    mapping = {
        NetworkErrorCategory.RATE_LIMIT: "403",
        NetworkErrorCategory.SSL_ERROR: "SSL",
        NetworkErrorCategory.TIMEOUT: "Timeout",
        NetworkErrorCategory.CONNECTION_ERROR: "Connection",
        NetworkErrorCategory.DNS_ERROR: "DNS",
        NetworkErrorCategory.HTTP_4XX: "HTTP 4xx",
        NetworkErrorCategory.HTTP_5XX: "HTTP 5xx",
        NetworkErrorCategory.RESPONSE_ERROR: "Response",
        NetworkErrorCategory.CONFIG_ERROR: "Config",
        NetworkErrorCategory.UNKNOWN: "Network",
    }
    return mapping.get(category, "Network")


def _append_tag(message: str, tech_tag: str) -> str:
    tag = tech_tag.strip()
    if not tag:
        return message
    return f"{message} ({tag})"


def _github_message(
    category: NetworkErrorCategory,
    tr: TranslateFn,
) -> str:
    if category == NetworkErrorCategory.RATE_LIMIT:
        return tr(
            "GitHub API rate limit exceeded. Please try again later or configure a GitHub Token."
        )
    if category == NetworkErrorCategory.SSL_ERROR:
        return tr(
            "GitHub SSL connection failed. Check system time, proxy, or certificate settings."
        )
    if category == NetworkErrorCategory.TIMEOUT:
        return tr(
            "GitHub request timed out. Check your network or proxy and try again."
        )
    if category == NetworkErrorCategory.DNS_ERROR:
        return tr("GitHub domain could not be resolved. Check DNS or network settings.")
    if category == NetworkErrorCategory.CONNECTION_ERROR:
        return tr("GitHub connection failed. Check your network and try again.")
    if category == NetworkErrorCategory.HTTP_4XX:
        return tr("GitHub request was rejected. Check the project URL or permissions.")
    if category == NetworkErrorCategory.HTTP_5XX:
        return tr("GitHub service is temporarily unavailable. Please try again later.")
    return tr("GitHub returned an invalid response. Please try again later.")


def _mirror_message(
    category: NetworkErrorCategory,
    tr: TranslateFn,
) -> str:
    if category == NetworkErrorCategory.SSL_ERROR:
        return tr(
            "MirrorChyan SSL connection failed. Check system time, proxy, or certificate settings."
        )
    if category == NetworkErrorCategory.TIMEOUT:
        return tr("MirrorChyan request timed out. Check your network or proxy.")
    if category == NetworkErrorCategory.DNS_ERROR:
        return tr(
            "MirrorChyan domain could not be resolved. Check DNS or network settings."
        )
    if category == NetworkErrorCategory.CONNECTION_ERROR:
        return tr("MirrorChyan connection failed. Check your network and try again.")
    if category == NetworkErrorCategory.HTTP_4XX:
        return tr("MirrorChyan request was rejected. Check CDK or resource settings.")
    if category == NetworkErrorCategory.HTTP_5XX:
        return tr("MirrorChyan service is temporarily unavailable.")
    if category == NetworkErrorCategory.MIRROR_KEY_EXPIRED:
        return tr("MirrorChyan CDK has expired.")
    if category == NetworkErrorCategory.MIRROR_KEY_INVALID:
        return tr("MirrorChyan CDK is invalid. Check your CDK in settings.")
    if category == NetworkErrorCategory.MIRROR_QUOTA_EXHAUSTED:
        return tr("MirrorChyan resource quota exhausted.")
    if category == NetworkErrorCategory.MIRROR_KEY_MISMATCHED:
        return tr("MirrorChyan CDK does not match this resource.")
    if category == NetworkErrorCategory.MIRROR_KEY_BLOCKED:
        return tr("This MirrorChyan CDK has been blocked.")
    if category == NetworkErrorCategory.MIRROR_TEST_DOWNLOAD:
        return tr("MirrorChyan test CDKs cannot download files.")
    if category == NetworkErrorCategory.MIRROR_RESOURCE_NOT_FOUND:
        return tr("MirrorChyan resource was not found. Check the resource ID.")
    if category == NetworkErrorCategory.MIRROR_INVALID_OS:
        return tr("MirrorChyan OS parameter is invalid for this resource.")
    if category == NetworkErrorCategory.MIRROR_INVALID_ARCH:
        return tr("MirrorChyan architecture parameter is invalid for this resource.")
    if category == NetworkErrorCategory.MIRROR_INVALID_CHANNEL:
        return tr("MirrorChyan channel parameter is invalid for this resource.")
    if category == NetworkErrorCategory.MIRROR_INVALID_PARAMS:
        return tr("MirrorChyan request parameters are invalid.")
    return tr("MirrorChyan update check failed.")


def _download_message(
    source: str,
    category: NetworkErrorCategory,
    tr: TranslateFn,
) -> str:
    if source == "github":
        if category == NetworkErrorCategory.TIMEOUT:
            return tr("GitHub download timed out. Check your network or proxy.")
        if category == NetworkErrorCategory.SSL_ERROR:
            return tr(
                "GitHub download SSL failed. Check certificate or proxy settings."
            )
        if category == NetworkErrorCategory.CONNECTION_ERROR:
            return tr("GitHub download connection failed. Check your network.")
        return tr("GitHub download failed. Please try again.")
    if category == NetworkErrorCategory.TIMEOUT:
        return tr("MirrorChyan download timed out. Check your network or proxy.")
    if category == NetworkErrorCategory.SSL_ERROR:
        return tr(
            "MirrorChyan download SSL failed. Check certificate or proxy settings."
        )
    if category == NetworkErrorCategory.CONNECTION_ERROR:
        return tr("MirrorChyan download connection failed. Check your network.")
    return tr("MirrorChyan download failed. Please try again.")


def update_network_message(
    source: str, category: NetworkErrorCategory, *, download: bool = False
) -> str:
    if download and category not in MIRROR_CODE_TO_CATEGORY.values():
        return _download_message(source, category, network_error_tr)
    if source == "mirror":
        return _mirror_message(category, network_error_tr)
    return _github_message(category, network_error_tr)


def _notice_message(
    channel: str,
    category: NetworkErrorCategory,
    tr: TranslateFn,
) -> str:
    label = NOTICE_CHANNEL_LABELS.get(channel, channel)
    if category == NetworkErrorCategory.SSL_ERROR:
        return tr(
            "{channel} send failed: SSL error. Check certificate or proxy settings."
        ).format(channel=label)
    if category == NetworkErrorCategory.TIMEOUT:
        return tr(
            "{channel} send failed: request timed out. Check your network."
        ).format(channel=label)
    if category == NetworkErrorCategory.DNS_ERROR:
        return tr(
            "{channel} send failed: domain could not be resolved. Check DNS settings."
        ).format(channel=label)
    if category == NetworkErrorCategory.CONNECTION_ERROR:
        return tr(
            "{channel} send failed: connection error. Check server address and network."
        ).format(channel=label)
    if category == NetworkErrorCategory.HTTP_4XX:
        return tr(
            "{channel} send failed: request rejected. Check URL, token, or webhook key."
        ).format(channel=label)
    if category == NetworkErrorCategory.HTTP_5XX:
        return tr(
            "{channel} send failed: remote service error. Try again later."
        ).format(channel=label)
    if category == NetworkErrorCategory.RESPONSE_ERROR:
        return tr(
            "{channel} send failed: invalid response from server. Check configuration."
        ).format(channel=label)
    return tr("{channel} send failed due to a network error.").format(channel=label)


def normalize_network_error(
    exc: BaseException,
    *,
    source: NoticeSource,
    tr: TranslateFn | None = None,
    response: requests.Response | None = None,
    context_label: str = "",
) -> NetworkErrorInfo:
    """Build the notification channel's standalone error message."""
    category = classify_request_exception(exc, response=response)
    message = _notice_message(source, category, tr or _default_tr)
    tag = _tech_tag_for_category(category)
    label = context_label or source
    return NetworkErrorInfo(
        category=category,
        level="warning",
        user_message=_append_tag(message, tag),
        tech_tag=tag,
        log_message=f"[{label}] {category.value}: {type(exc).__name__}: {exc}",
    )


def set_notice_error_context(channel: str, info: NetworkErrorInfo) -> None:
    _notice_error_context[channel] = info


def pop_notice_error_context(channel: str) -> NetworkErrorInfo | None:
    return _notice_error_context.pop(channel, None)


def channel_from_send_func(send_func_name: str) -> str:
    return SEND_FUNC_TO_CHANNEL.get(send_func_name, send_func_name)


def format_notice_result_message(
    send_func_name: str,
    error_code: int,
    tr: TranslateFn | None = None,
) -> str:
    translate = tr or _default_tr
    channel = channel_from_send_func(send_func_name)
    label = NOTICE_CHANNEL_LABELS.get(channel, channel)

    if error_code == 0:
        return translate("{channel} sent successfully.").format(channel=label)
    if error_code == 1:
        return translate("{channel} notifications are disabled.").format(channel=label)
    if error_code == 2:
        return translate("{channel}: required settings are empty.").format(
            channel=label
        )
    if error_code == 3:
        return translate("{channel}: invalid URL or parameter format.").format(
            channel=label
        )
    if error_code == 4:
        cached = pop_notice_error_context(channel)
        if cached is not None:
            return cached.user_message
        return translate(
            "{channel} send failed due to a network error. (Network)"
        ).format(channel=label)
    if error_code == 5:
        return translate(
            "{channel} send failed: server returned an error. Check webhook or token."
        ).format(channel=label)
    if error_code == 7:
        return translate(
            "{channel}: SMTP port must be a valid number. (Config)"
        ).format(channel=label)
    if error_code == 8:
        cached = pop_notice_error_context(channel)
        if cached is not None:
            return cached.user_message
        return translate(
            "{channel} SMTP connection failed. Check server address, port, and credentials. (Connection)"
        ).format(channel=label)
    return translate("{channel} send failed with an unknown error. (Unknown)").format(
        channel=label
    )
