"""Channel protocols. Each call receives a fixed destination and a prepared message."""

from __future__ import annotations

import base64
import hmac
import smtplib
import time
from collections.abc import Mapping
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from enum import IntEnum

import requests

from app.utils.logger import logger
from app.utils.notice_content import NoticePayload
from app.utils.notice_image import DEFAULT_MAX_IMAGE_BYTES, encode_image_payload

TIMEOUT = 15
Values = Mapping[str, str | bool]


class Code(IntEnum):
    SUCCESS = 0
    PARAM_EMPTY = 2
    PARAM_INVALID = 3
    NETWORK_ERROR = 4
    RESPONSE_ERROR = 5
    UNKNOWN_ERROR = 6
    SMTP_PORT_INVALID = 7
    SMTP_CONNECT_FAILED = 8


def _text(values: Values, key: str) -> str:
    # Only the SMTP SSL switch is a boolean.
    value = values[key]
    if not isinstance(value, str):
        raise TypeError(f"Expected a text field for {key}")
    return value


def _truncate(text: str, limit: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    suffix = "\n\n…"
    return encoded[: limit - len(suffix.encode())].decode("utf-8", "ignore") + suffix


def _post_json(url, body, **kwargs) -> dict:
    response = requests.post(url, json=body, timeout=TIMEOUT, **kwargs)
    if not 200 <= response.status_code < 300:
        raise requests.HTTPError(response=response)
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Invalid notification response")  # noqa: TRY004 - protocol data error
    return data


def _status(accepted: bool) -> Code:
    return Code.SUCCESS if accepted else Code.RESPONSE_ERROR


def dingtalk(values: Values, message: NoticePayload) -> Code:
    params = {}
    if secret := _text(values, "token"):
        timestamp = str(round(time.time() * 1000))
        digest = hmac.digest(
            secret.encode(), f"{timestamp}\n{secret}".encode(), "sha256"
        )
        params = {"timestamp": timestamp, "sign": base64.b64encode(digest).decode()}
    body = {
        "msgtype": "markdown",
        "markdown": {
            "title": message.title,
            "text": _truncate(message.markdown_body, 19000),
        },
    }
    data = _post_json(_text(values, "url"), body, params=params)
    return _status(data.get("errcode") == 0)


def lark(values: Values, message: NoticePayload) -> Code:
    timestamp = str(round(time.time()))
    key = f"{timestamp}\n{_text(values, 'token')}".encode()
    digest = hmac.digest(key, b"", "sha256")
    body = {
        "timestamp": timestamp,
        "sign": base64.b64encode(digest).decode(),
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {"title": {"tag": "plain_text", "content": message.title}},
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": _truncate(message.markdown_body, 28000),
                    },
                }
            ],
        },
    }
    return _status(_post_json(_text(values, "url"), body).get("code") == 0)


def _mail(user: str, receiver: str, message: NoticePayload):
    if message.image_bytes:
        image = encode_image_payload(message.image_bytes)
        mail = MIMEMultipart("related")
        body = message.html_body + (
            '<div style="margin-top:16px"><img src="cid:screenshot" '
            'alt="screenshot" style="max-width:100%;height:auto"></div>'
        )
        mail.attach(MIMEText(body, "html", "utf-8"))
        for disposition in ("inline", "attachment"):
            part = MIMEImage(image.data, _subtype=image.mime_type.split("/")[1])
            if disposition == "inline":
                part.add_header("Content-ID", "<screenshot>")
            part.add_header("Content-Disposition", disposition, filename=image.filename)
            mail.attach(part)
    else:
        mail = MIMEText(message.html_body, "html", "utf-8")
    mail["Subject"] = message.title
    mail["From"] = user
    mail["To"] = receiver
    return mail


def smtp(values: Values, message: NoticePayload) -> Code:
    user, receiver = _text(values, "user"), _text(values, "receiver")
    host, port = _text(values, "host"), int(_text(values, "port"))
    mail = _mail(user, receiver, message)
    connect = smtplib.SMTP_SSL if values["ssl"] else smtplib.SMTP
    logged_in = False
    try:
        with connect(host, port, timeout=TIMEOUT) as client:
            client.login(user, _text(values, "token"))
            logged_in = True
            refused = client.sendmail(user, receiver, mail.as_string())
            return _status(not refused)
    except TimeoutError:
        raise
    except OSError:
        return Code.NETWORK_ERROR if logged_in else Code.SMTP_CONNECT_FAILED


def wxpusher(values: Values, message: NoticePayload) -> Code:
    content = message.html_body
    if message.image_bytes:
        image = encode_image_payload(message.image_bytes, max_bytes=40 * 1024)
        extra = (
            '<div style="margin-top:16px">'
            f'<img src="{image.data_uri}" alt="screenshot" '
            'style="max-width:100%;height:auto"></div>'
        )
        if len((content + extra).encode()) <= 65000:
            content += extra
        else:
            logger.warning("WxPusher 截图超过内容限制，本次仅发送正文")
    body = {
        "content": content,
        "summary": message.title,
        "contentType": 2,
        "spt": _text(values, "token"),
    }
    data = _post_json(
        "https://wxpusher.zjiecode.com/api/send/message/simple-push", body
    )
    return _status(data.get("code") == 1000)


def qywx(values: Values, message: NoticePayload) -> Code:
    url = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"
    params = {"key": _text(values, "token")}
    body = {
        "msgtype": "markdown",
        "markdown": {"content": _truncate(message.markdown_body, 3900)},
    }
    if _post_json(url, body, params=params).get("errcode") != 0:
        return Code.RESPONSE_ERROR
    # A failed second call must not cause a duplicate delivery of the text.
    if message.image_bytes:
        try:
            image = encode_image_payload(message.image_bytes)
            if len(image.data) > DEFAULT_MAX_IMAGE_BYTES:
                logger.warning("企业微信截图超过 2MB，已跳过图片消息")
            else:
                body = {
                    "msgtype": "image",
                    "image": {"base64": image.base64_data, "md5": image.md5},
                }
                if _post_json(url, body, params=params).get("errcode") != 0:
                    logger.warning("企业微信正文已发送，但图片请求被拒绝")
        except (OSError, ValueError, TypeError) as exc:
            logger.warning(
                "企业微信正文已发送，但图片发送失败 (%s)", type(exc).__name__
            )
    return Code.SUCCESS


def gotify(values: Values, message: NoticePayload) -> Code:
    response = requests.post(
        _text(values, "url"),
        json={
            "title": message.title,
            "message": message.plain_text,
            "priority": int(_text(values, "priority")),
        },
        headers={"X-Gotify-Key": _text(values, "token")},
        timeout=TIMEOUT,
    )
    return _status(response.status_code == 200)


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"} if token else {}


def webhook(values: Values, message: NoticePayload) -> Code:
    headers = _bearer(_text(values, "token"))
    fields = {
        "title": message.title,
        "message": message.plain_text,
        "text": message.plain_text,
        "html": message.html_body,
        "markdown": message.markdown_body,
    }
    body = dict(fields)
    image = encode_image_payload(message.image_bytes) if message.image_bytes else None
    if image:
        body.update(
            image_base64=image.base64_data,
            image_md5=image.md5,
            image_content_type=image.mime_type,
        )
    response = requests.post(_text(values, "url"), json=body, headers=headers, timeout=TIMEOUT)
    if image and response.status_code in {400, 413, 415, 422}:
        response = requests.post(
            _text(values, "url"),
            data={**fields, "content": message.plain_text},
            files={"image": (image.filename, image.data, image.mime_type)},
            headers=headers,
            timeout=TIMEOUT,
        )
    return _status(200 <= response.status_code < 300)


def onebot(values: Values, message: NoticePayload) -> Code:
    text = "\n".join(
        part for part in (message.title.strip(), message.plain_text.strip()) if part
    )
    segments = []
    if text:
        segments.append({"type": "text", "data": {"text": text}})
    if message.image_bytes:
        image = encode_image_payload(message.image_bytes)
        segments.append(
            {"type": "image", "data": {"file": f"base64://{image.base64_data}"}}
        )
    if not segments:
        return Code.PARAM_EMPTY

    target = _text(values, "target_type")
    key = "group_id" if target == "group" else "user_id"
    data = _post_json(
        f"{_text(values, 'url').rstrip('/')}/send_{target}_msg",
        {key: int(_text(values, "target_id")), "message": segments},
        headers=_bearer(_text(values, "token")),
    )
    return _status(
        str(data.get("status")).lower() == "ok" and data.get("retcode") in (0, "0")
    )
