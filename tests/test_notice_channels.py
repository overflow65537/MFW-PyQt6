"""Exercise all outbound protocols without creating a connection."""

import base64
import hashlib
import hmac
import smtplib
from dataclasses import replace
from email import message_from_string, policy
from unittest.mock import MagicMock, Mock, patch

import pytest
import requests

from app.utils import notice_channels as protocol
from app.utils.network_error_helper import NetworkErrorCategory
from app.utils.notice import deliver
from app.utils.notice_channels import Code
from app.utils.notice_content import build_simple_message
from app.utils.notice_settings import CHANNELS, Destination

IMAGE = b"\x89PNG\r\n\x1a\nimage"
PAYLOAD = build_simple_message("Title", "Body", timestamp="now", image_bytes=IMAGE)
TEXT = replace(PAYLOAD, image_bytes=None)
HTTP_CHANNELS = [channel for channel in CHANNELS if channel.name != "SMTP"]


def response(data=None, status=200):
    reply = Mock(status_code=status)
    reply.json.return_value = data
    return reply


@pytest.fixture(autouse=True)
def post(monkeypatch):
    http = Mock()
    monkeypatch.setattr(requests, "post", http)
    return http


@pytest.fixture(autouse=True)
def smtp_clients(monkeypatch):
    plain = MagicMock(side_effect=AssertionError)
    secure = MagicMock(side_effect=AssertionError)
    monkeypatch.setattr(smtplib, "SMTP", plain)
    monkeypatch.setattr(smtplib, "SMTP_SSL", secure)
    return plain, secure


def test_dingtalk_markdown_and_signed_query(post):
    post.return_value = response({"errcode": 0})
    with patch.object(protocol.time, "time", return_value=1234):
        result = protocol.dingtalk({"url": "endpoint", "token": "secret"}, PAYLOAD)
    assert result == Code.SUCCESS
    request = post.call_args.kwargs
    expected = hmac.digest(b"secret", b"1234000\nsecret", "sha256")
    assert request["params"] == {
        "timestamp": "1234000",
        "sign": base64.b64encode(expected).decode(),
    }
    assert request["json"] == {
        "msgtype": "markdown",
        "markdown": {"title": PAYLOAD.title, "text": PAYLOAD.markdown_body},
    }
    protocol.dingtalk({"url": "endpoint", "token": ""}, PAYLOAD)
    assert post.call_args.kwargs["params"] == {}


def test_lark_uses_signed_interactive_markdown_card(post):
    post.return_value = response({"code": 0})
    with patch.object(protocol.time, "time", return_value=1234):
        result = protocol.lark({"url": "endpoint", "token": "secret"}, PAYLOAD)
    assert result == Code.SUCCESS
    body = post.call_args.kwargs["json"]
    assert body["timestamp"] == "1234"
    digest = hmac.digest(b"1234\nsecret", b"", "sha256")
    assert body["sign"] == base64.b64encode(digest).decode()
    assert body["msg_type"] == "interactive"
    assert body["card"]["elements"][0]["text"] == {
        "tag": "lark_md",
        "content": PAYLOAD.markdown_body,
    }


@pytest.mark.parametrize("ssl", [True, False])
@pytest.mark.parametrize("image", [True, False])
def test_smtp_headers_body_and_inline_and_attached_screenshot(ssl, image, smtp_clients):
    plain, secure = smtp_clients
    method = secure if ssl else plain
    method.side_effect = None
    client = method.return_value.__enter__.return_value
    client.sendmail.return_value = {}
    values = {
        "host": "localhost",
        "port": "25",
        "user": "a@example.invalid",
        "receiver": "b@example.invalid",
        "ssl": ssl,
        "token": "test-password",
    }
    assert protocol.smtp(values, PAYLOAD if image else TEXT) == Code.SUCCESS
    method.assert_called_once_with("localhost", 25, timeout=protocol.TIMEOUT)
    client.login.assert_called_once_with(values["user"], values["token"])
    sender, receiver, data = client.sendmail.call_args.args
    mail = message_from_string(data, policy=policy.default)
    assert mail["From"] == sender == values["user"]
    assert mail["To"] == receiver == values["receiver"]
    assert mail["Subject"] == "Title"
    if image:
        assert mail.get_content_type() == "multipart/related"
        images = [
            part for part in mail.walk() if part.get_content_maintype() == "image"
        ]
        assert [part.get_content_disposition() for part in images] == [
            "inline",
            "attachment",
        ]
        assert images[0]["Content-ID"] == "<screenshot>"
        assert all(part.get_payload(decode=True) == IMAGE for part in images)
        assert "cid:screenshot" in next(mail.iter_parts()).get_content()
    else:
        assert mail.get_content_type() == "text/html"
        assert PAYLOAD.html_body in mail.get_content()
    method.return_value.__exit__.assert_called_once()


def test_smtp_login_failure_closes_connection_and_redacts_error(smtp_clients):
    plain, _ = smtp_clients
    plain.side_effect = None
    client = plain.return_value.__enter__.return_value
    client.login.side_effect = smtplib.SMTPAuthenticationError(535, b"private")
    values = {
        "host": "localhost",
        "port": "25",
        "user": "user",
        "receiver": "receiver",
        "ssl": False,
        "token": "private",
    }
    target = Destination(next(c for c in CHANNELS if c.name == "SMTP"), values)
    result = deliver(target, PAYLOAD)
    assert result.code == Code.SMTP_CONNECT_FAILED
    assert "private" not in result.message
    plain.return_value.__exit__.assert_called_once()
    client.sendmail.assert_not_called()


def test_wxpusher_inline_data_and_size_fallback(post):
    post.return_value = response({"code": 1000})
    assert protocol.wxpusher({"token": "fixture"}, PAYLOAD) == Code.SUCCESS
    body = post.call_args.kwargs["json"]
    assert body["spt"] == "fixture" and body["contentType"] == 2
    assert body["summary"] == PAYLOAD.title
    assert body["content"].startswith(PAYLOAD.html_body)
    assert "data:image/png;base64," in body["content"]
    large = replace(PAYLOAD, html_body="x" * 65000)
    assert protocol.wxpusher({"token": "fixture"}, large) == Code.SUCCESS
    assert post.call_args.kwargs["json"]["content"] == large.html_body


def test_qywx_text_before_image_and_image_failure_preserves_text_success(post):
    post.side_effect = [response({"errcode": 0}), response({"errcode": 1})]
    long_message = replace(PAYLOAD, markdown_body="测" * 5000)
    assert protocol.qywx({"token": "fixture"}, long_message) == Code.SUCCESS
    text, image = post.call_args_list
    content = text.kwargs["json"]["markdown"]["content"]
    assert len(content.encode()) <= 3900 and content.endswith("…")
    assert text.kwargs["params"] == image.kwargs["params"] == {"key": "fixture"}
    assert image.kwargs["timeout"] == protocol.TIMEOUT
    assert image.kwargs["json"] == {
        "msgtype": "image",
        "image": {
            "base64": base64.b64encode(IMAGE).decode(),
            "md5": hashlib.md5(IMAGE).hexdigest(),
        },
    }


def test_gotify_plain_text_and_priority(post):
    post.return_value = response()
    assert (
        protocol.gotify({"url": "endpoint", "token": "key", "priority": "10"}, PAYLOAD)
        == Code.SUCCESS
    )
    request = post.call_args.kwargs
    assert request["headers"]["X-Gotify-Key"] == "key"
    assert request["json"] == {
        "title": "Title",
        "message": PAYLOAD.plain_text,
        "priority": 10,
    }


@pytest.mark.parametrize("status", [400, 413, 415, 422])
def test_webhook_json_to_multipart_reuses_image_and_authentication(post, status):
    post.side_effect = [response(status=status), response(status=204)]
    assert (
        protocol.webhook({"url": "endpoint", "token": "key"}, PAYLOAD) == Code.SUCCESS
    )
    first, retry = post.call_args_list
    body = first.kwargs["json"]
    assert body["html"] == PAYLOAD.html_body
    assert body["markdown"] == PAYLOAD.markdown_body
    assert body["text"] == body["message"] == PAYLOAD.plain_text
    assert body["image_content_type"] == "image/png"
    assert body["image_base64"] == base64.b64encode(IMAGE).decode()
    assert body["image_md5"] == hashlib.md5(IMAGE).hexdigest()
    assert (
        retry.kwargs["data"]["content"]
        == retry.kwargs["data"]["text"]
        == PAYLOAD.plain_text
    )
    assert retry.kwargs["files"]["image"] == ("screenshot.png", IMAGE, "image/png")
    assert (
        first.kwargs["headers"]
        == retry.kwargs["headers"]
        == {"Authorization": "Bearer key"}
    )
    assert retry.kwargs["timeout"] == protocol.TIMEOUT


@pytest.mark.parametrize(
    ("payload", "status"), [(TEXT, 413), (PAYLOAD, 401), (PAYLOAD, 500)]
)
def test_webhook_rejections_without_retry(post, payload, status):
    post.return_value = response(status=status)
    assert (
        protocol.webhook({"url": "endpoint", "token": ""}, payload)
        == Code.RESPONSE_ERROR
    )
    assert post.call_count == 1
    assert "Authorization" not in post.call_args.kwargs["headers"]
    if payload.image_bytes is None:
        assert not any(
            key.startswith("image_") for key in post.call_args.kwargs["json"]
        )


@pytest.mark.parametrize(
    ("target", "key"), [("private", "user_id"), ("group", "group_id")]
)
@pytest.mark.parametrize("image", [True, False])
def test_onebot_endpoint_auth_and_segments(post, target, key, image):
    values = {
        "url": "http://localhost/",
        "target_type": target,
        "target_id": "123456",
        "token": "key" if image else "",
    }
    post.return_value = response({"status": "ok", "retcode": "0"})
    assert protocol.onebot(values, PAYLOAD if image else TEXT) == Code.SUCCESS
    assert post.call_args.args[0] == f"http://localhost/send_{target}_msg"
    assert post.call_args.kwargs["headers"] == (
        {"Authorization": "Bearer key"} if image else {}
    )
    segments = [{"type": "text", "data": {"text": "Title\n" + PAYLOAD.plain_text}}]
    if image:
        segments.append(
            {
                "type": "image",
                "data": {"file": "base64://" + base64.b64encode(IMAGE).decode()},
            }
        )
    assert post.call_args.kwargs["json"] == {key: 123456, "message": segments}


@pytest.mark.parametrize("channel", HTTP_CHANNELS, ids=lambda c: c.name)
@pytest.mark.parametrize("failure", ["timeout", "rejected", "invalid-json"])
def test_http_errors_and_redaction(post, channel, failure, caplog):
    values = {
        "url": "https://test.invalid/private",
        "token": "private",
        "priority": "2",
        "target_type": "private",
        "target_id": "1",
    }
    target = Destination(channel, values)
    if failure == "timeout":
        post.side_effect = requests.Timeout("secret-key")
    elif failure == "rejected":
        status = 500 if channel.name in {"Webhook", "Gotify"} else 200
        post.return_value = response(
            {"errcode": 4, "code": -1, "retcode": 99, "detail": "secret-key"}, status
        )
    else:
        post.return_value = response()
        post.return_value.json.side_effect = ValueError("secret-key")
    result = deliver(target, PAYLOAD)
    assert result.channel == channel.name
    assert post.call_count == 1
    assert 0 < post.call_args.kwargs["timeout"] <= 30
    if failure == "timeout":
        assert result.category == NetworkErrorCategory.TIMEOUT
    elif failure == "rejected":
        assert result.code == Code.RESPONSE_ERROR
    elif channel.name in {"Webhook", "Gotify"}:
        assert result.code == Code.SUCCESS  # HTTP status alone is authoritative.
    else:
        assert result.category == NetworkErrorCategory.RESPONSE_ERROR
    for private in ("secret-key", "test.invalid", "Body"):
        assert private not in result.message and private not in caplog.text
