"""Real Qt controls, a throwaway configuration and an offline notification queue."""

import json
from dataclasses import replace
from threading import Event as Gate
from unittest.mock import Mock, patch

import pytest
from cryptography.fernet import Fernet
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.core.model import Event, Outcome, RunMode, RunResult
from app.desktop.notifications import RunNotifications
from app.utils import notice
from app.utils.crypto import crypto_manager
from app.utils.notice_channels import Code
from app.utils.notice_content import build_simple_message
from app.utils.notice_settings import (
    CHANNELS,
    Timing,
    enabled_destinations,
    save_values,
)
from app.view.setting_interface.notifications import NotificationSettings
from app.view.setting_interface.widget.notice_type import (
    BaseNoticeType,
    NoticeTimingDialog,
)


@pytest.fixture
def host(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cfg._cfg, "file", tmp_path / "config.json")
    monkeypatch.setattr(crypto_manager, "_fernet", Fernet(Fernet.generate_key()))
    items = [
        item
        for item in vars(type(cfg)).values()
        if getattr(item, "group", None) == "Notice"
    ]
    old = {item: cfg.get(item) for item in items}
    for item in items:
        cfg.set(item, item.defaultValue, save=False)
    cfg.save()
    window = QWidget()
    window.resize(900, 700)
    window.show()
    try:
        yield window
    finally:
        window.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        for item, value in old.items():
            cfg.set(item, value, save=False)


@pytest.fixture
def sender(monkeypatch):
    worker = notice.NoticeSendThread()
    worker.add_task = Mock(return_value=True)
    monkeypatch.setattr(
        "app.view.setting_interface.widget.notice_type.send_thread", worker
    )
    return worker


def dialog(host, name="Webhook"):
    channel = next(c for c in CHANNELS if c.name == name)
    box = BaseNoticeType(host, channel)
    box.show()
    QApplication.processEvents()
    return box


def test_each_channel_has_one_form_and_one_secret(host):
    page = NotificationSettings(host)
    assert {c.name for c in CHANNELS} == {
        "DingTalk",
        "Lark",
        "SMTP",
        "WxPusher",
        "QYWX",
        "Gotify",
        "Webhook",
        "OneBot",
    }
    assert len(page.channels) == 8
    with patch.object(cfg, "save") as save:
        for channel in CHANNELS:
            assert channel.status in page.channels
            box = dialog(host, channel.name)
            assert set(box.inputs) == {f.key for f in channel.fields}
            assert "token" in box.inputs
            box.cancelButton.click()
        save.assert_not_called()


@pytest.mark.parametrize("dismiss", ["cancel", "escape", "close"])
def test_draft_test_and_dismissal_never_touch_saved_settings(host, sender, dismiss):
    before = cfg._cfg.file.read_bytes()
    box = dialog(host)
    with (
        patch.object(cfg, "set", wraps=cfg.set) as write,
        patch.object(cfg, "save", wraps=cfg.save) as save,
        patch.object(
            crypto_manager, "encrypt_text", wraps=crypto_manager.encrypt_text
        ) as encrypt,
    ):
        box.inputs["url"].setText("https://draft.invalid/hook")
        box.inputs["token"].setText("draftsecret")
        assert not box.enabled.isChecked()
        box.testButton.click()
        box.on_test()
        sender.add_task.assert_called_once()
        target, message = sender.add_task.call_args.args
        box.inputs["url"].setText("https://changed.invalid")
        box.enabled.setChecked(True)
        assert target.values == {
            "url": "https://draft.invalid/hook",
            "token": "draftsecret",
        }
        assert "draftsecret" not in repr(target)
        assert message.image_bytes is None
        with pytest.raises(TypeError):
            target.values["token"] = "changed"
        if dismiss == "cancel":
            box.cancelButton.click()
        elif dismiss == "escape":
            QTest.keyClick(box, Qt.Key.Key_Escape)
        else:
            box.close()
        assert box.result() == QDialog.DialogCode.Rejected and not box.isVisible()
        write.assert_not_called()
        save.assert_not_called()
        encrypt.assert_not_called()
    assert cfg._cfg.file.read_bytes() == before


def test_late_test_result_does_not_release_next_form(host, sender):
    ids = []
    box = None
    for _ in range(2):
        box = dialog(host)
        box.inputs["url"].setText("http://test.invalid")
        box.testButton.click()
        ids.append(sender.add_task.call_args.kwargs["request_id"])
        if len(ids) == 1:
            box.close()
            box.deleteLater()
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert box is not None
    assert ids[0] != ids[1]
    sender.test_finished.emit(ids[0])
    assert not box.testButton.isEnabled()
    sender.test_finished.emit(ids[1])
    assert box.testButton.isEnabled()


def test_confirm_saves_once_and_reuses_unmodified_ciphertext(host):
    save_values(
        {
            cfg.Notice_Qmsg_key: "legacy",
            cfg.Notice_SMTP_user_name: "mail",
            cfg.when_start_up: True,
        }
    )
    box = dialog(host)
    box.inputs["url"].setText(" https://a.invalid ")
    box.inputs["token"].setText("unique-secret")
    box.enabled.setChecked(True)
    with patch.object(cfg, "save", wraps=cfg.save) as save:
        box.yesButton.click()
        save.assert_called_once()
    assert box.result() == QDialog.DialogCode.Accepted
    assert cfg.get(cfg.Notice_Webhook_status)
    data = cfg._cfg.file.read_text(encoding="utf-8")
    assert "unique-secret" not in data
    saved = json.loads(data)["Notice"]
    assert saved["Webhook_url"] == "https://a.invalid"
    assert saved["SMTP_uesr_name"] == "mail" and saved["Qmsg_key"] == "legacy"
    assert saved["when_start_up"] is True
    secret = saved["Webhook_token"]
    assert crypto_manager.decrypt_text(secret) == "unique-secret"
    box = dialog(host)
    assert box.inputs["token"].text() == "unique-secret"
    box.inputs["url"].setText("https://b.invalid")
    box.yesButton.click()
    assert cfg.get(cfg.Notice_Webhook_token) == secret
    assert cfg.get(cfg.Notice_Webhook_url) == "https://b.invalid"


@pytest.mark.parametrize("failure", ["encryption", "save"])
def test_save_failure_keeps_draft_and_rolls_back_all_values(host, failure):
    box = dialog(host)
    before = cfg._cfg.file.read_bytes()
    box.enabled.setChecked(True)
    box.inputs["url"].setText("http://test.invalid")
    box.inputs["token"].setText("secret")
    owner, method = (
        (crypto_manager, "encrypt_text") if failure == "encryption" else (cfg, "save")
    )
    with patch.object(owner, method, side_effect=OSError("private-data")):
        box.yesButton.click()
    assert box.isVisible() and box.inputs["token"].text() == "secret"
    assert cfg._cfg.file.read_bytes() == before
    assert cfg.get(cfg.Notice_Webhook_url) == cfg.get(cfg.Notice_Webhook_token) == ""
    assert not cfg.get(cfg.Notice_Webhook_status)
    box.yesButton.click()
    assert box.result() == QDialog.DialogCode.Accepted


def test_bad_ciphertext_never_becomes_an_anonymous_request(host, sender):
    save_values(
        {
            cfg.Notice_Webhook_url: "http://service.invalid",
            cfg.Notice_Webhook_status: True,
            cfg.Notice_Webhook_token: "damaged",
        }
    )
    warning = Mock()
    signalBus.info_bar_requested.connect(warning)
    try:
        assert enabled_destinations() == ()
        box = dialog(host)
        assert warning.call_args.args[0] == "warning"
        box.testButton.click()
        box.yesButton.click()
        assert box.isVisible()
        sender.add_task.assert_not_called()
        box.enabled.setChecked(False)
        box.inputs["url"].setText("broken")
        box.yesButton.click()
        assert box.result() == QDialog.DialogCode.Accepted
        assert not cfg.get(cfg.Notice_Webhook_status)
        assert cfg.get(cfg.Notice_Webhook_token) == "damaged"
        box = dialog(host)
        box.enabled.setChecked(True)
        box.inputs["url"].setText("https://service.invalid")
        box.inputs["token"].setText("replacement")
        box.yesButton.click()
        assert enabled_destinations()[0].values["token"] == "replacement"
    finally:
        signalBus.info_bar_requested.disconnect(warning)


@pytest.mark.parametrize(
    ("name", "field", "invalid"),
    [
        ("SMTP", "port", "99999"),
        ("Gotify", "priority", "11"),
        ("OneBot", "target_id", "no"),
        ("Webhook", "url", "ftp://invalid"),
    ],
)
def test_invalid_draft_neither_tests_nor_enables(host, sender, name, field, invalid):
    box = dialog(host, name)
    for key, control in box.inputs.items():
        if key not in ("ssl", "target_type"):
            control.setText("https://test.invalid" if key == "url" else "1")
    box.inputs[field].setText(invalid)
    box.enabled.setChecked(True)
    with patch.object(cfg, "save") as save:
        box.testButton.click()
        box.yesButton.click()
        assert box.isVisible()
        sender.add_task.assert_not_called()
        save.assert_not_called()


def test_legacy_numeric_priority_and_broken_port_can_be_disabled(host):
    save_values(
        {
            cfg.Notice_Gotify_priority: 0,
            cfg.Notice_SMTP_status: True,
            cfg.Notice_SMTP_sever_port: "invalid",
        }
    )
    box = dialog(host, "Gotify")
    assert box.inputs["priority"].text() == "0"
    box.cancelButton.click()
    box = dialog(host, "SMTP")
    box.enabled.setChecked(False)
    box.yesButton.click()
    assert not cfg.get(cfg.Notice_SMTP_status)
    assert box.result() == QDialog.DialogCode.Accepted


def test_seven_timings_only_save_on_confirmation(host):
    box = NoticeTimingDialog(host)
    box.show()
    assert len(box.checkboxes) == 7
    assert box.checkboxes[cfg.when_task_timeout].isChecked()
    box.checkboxes[cfg.when_task_timeout].click()
    box.cancelButton.click()
    assert cfg.get(cfg.when_task_timeout)
    box = NoticeTimingDialog(host)
    box.show()
    box.checkboxes[cfg.when_task_timeout].click()
    box.checkboxes[cfg.when_flow_started].click()
    with patch.object(cfg, "save", side_effect=OSError):
        box.yesButton.click()
    assert box.isVisible()
    assert cfg.get(cfg.when_task_timeout) and not cfg.get(cfg.when_flow_started)
    with patch.object(cfg, "save", wraps=cfg.save) as save:
        box.yesButton.click()
        save.assert_called_once()
    assert not cfg.get(cfg.when_task_timeout) and cfg.get(cfg.when_flow_started)


def _event(kind, image=None, **data):
    return Event(kind, "config", "run", 1, "task", data, image=image)


def test_live_events_use_separate_run_snapshots_and_logs(host, monkeypatch):
    submit = Mock(return_value=True)
    monkeypatch.setattr(notice.send_thread, "add_task", submit)
    save_values(
        {
            cfg.Notice_Webhook_status: True,
            cfg.Notice_Webhook_url: "https://first.invalid",
            cfg.Notice_Webhook_token: crypto_manager.encrypt_text("first"),
            cfg.notice_send_screenshot: True,
            **{timing.item: True for timing in Timing},
        }
    )
    a = RunNotifications("A", False, Mock())
    save_values(
        {
            cfg.Notice_Webhook_url: "http://second.invalid",
            cfg.Notice_Webhook_token: crypto_manager.encrypt_text("second"),
            cfg.notice_send_screenshot: False,
            cfg.when_task_success: False,
        }
    )
    b = RunNotifications("B", False, Mock())
    assert "task_succeeded" in a.images
    assert b.images == {"notification_requested"}
    save_values({cfg.Notice_Webhook_status: False})
    assert not RunNotifications("C", False, Mock()).images
    with patch.object(cfg, "get", side_effect=AssertionError("read after snapshot")):
        a.consume(_event("run_started", name="A"))
        a.consume(_event("device_ready", b"connected"))
        a.consume(_event("connection_failed", code="no-device"))
        a.consume(
            _event(
                "task_finished",
                b"error",
                outcome=Outcome.FAILED,
                name="T",
                code="failed",
            )
        )
        for run in (b, a):
            run.consume(
                _event("task_finished", b"ok", outcome=Outcome.SUCCEEDED, name="T")
            )
        a.collect("INFO", "evicted")
        for i in range(500):
            a.collect("INFO", "first-log")
        b.collect("INFO", "second-log")
        a.consume(_event("run_summary", b"summary"))
        b.consume(_event("run_summary"))
        for run in (b, a):
            run.finish(
                RunResult(run.name, "run", RunMode(), Outcome.SUCCEEDED, (), True, 1),
                "Task Flow Completed",
            )
    calls = [call.args for call in submit.call_args_list]
    assert [target.values["token"] for target, _ in calls] == ["first"] * 5 + [
        "second",
        "first",
    ]
    assert [msg.image_bytes for _, msg in calls] == [
        None,
        b"connected",
        None,
        b"error",
        b"ok",
        None,
        b"summary",
    ]
    for target, message in calls:
        assert target.values["token"] in target.values["url"]
        assert message.title.startswith(
            "[A]" if target.values["token"] == "first" else "[B]"
        )
    first_log = calls[-1][1].plain_text
    second_log = calls[-2][1].plain_text
    assert first_log.count("first-log") == 500
    assert "second-log" not in first_log and "evicted" not in first_log
    assert "second-log" in second_log and "first-log" not in second_log


def test_text_only_channels_and_explicit_events(host, monkeypatch):
    submit = Mock(return_value=True)
    monkeypatch.setattr(notice.send_thread, "add_task", submit)
    save_values(
        {
            cfg.Notice_DingTalk_status: True,
            cfg.Notice_DingTalk_url: "https://oapi.dingtalk.com/robot/send?access_token=mock",
            cfg.notice_send_screenshot: True,
            **{timing.item: False for timing in Timing},
        }
    )
    system = Mock()
    run = RunNotifications("A", False, Mock(), notify=system)
    assert not run.images
    run.consume(_event("run_started", name="A"))
    run.consume(_event("notification_requested", title="explicit", text="body"))
    run.consume(
        _event(
            "rule",
            name="T",
            system=True,
            external=True,
            decision={"allow": False, "code": "skip"},
        )
    )
    run.consume(_event("system_notification", text="system"))
    assert system.call_count == 2
    assert submit.call_count == 2
    assert submit.call_args_list[0].args[1].title == "explicit"
    assert "T" in submit.call_args_list[1].args[1].plain_text


@pytest.mark.parametrize(
    ("single", "stopped", "started"),
    [(True, False, True), (False, True, True), (False, False, False)],
)
def test_no_end_summary_for_single_stopped_or_unstarted_run(
    host, monkeypatch, single, stopped, started
):
    submit = Mock(return_value=True)
    monkeypatch.setattr(notice.send_thread, "add_task", submit)
    save_values(
        {cfg.Notice_Webhook_status: True, cfg.Notice_Webhook_url: "http://test.invalid"}
    )
    run = RunNotifications("A", single, Mock())
    run.consume(_event("run_summary", b"image"))
    run.finish(
        RunResult(
            "A",
            "run",
            RunMode(),
            Outcome.SUCCEEDED,
            (),
            started,
            1,
            stop_requested=stopped,
        ),
        "Task Flow Completed",
    )
    assert run.summary_image is None
    submit.assert_not_called()


def test_worker_shutdown_drains_in_order_and_never_reopens(host):
    save_values(
        {cfg.Notice_Webhook_status: True, cfg.Notice_Webhook_url: "http://old.invalid"}
    )
    (old,) = enabled_destinations()
    worker = notice.NoticeSendThread()
    gate = Gate()
    entered = Gate()
    delivered = []
    finished = []
    worker.test_finished.connect(finished.append)

    def send(values, payload):
        delivered.append((values["url"], payload.title))
        if payload.title == "first":
            entered.set()
            gate.wait(3)
            raise RuntimeError("secret-key")
        return Code.SUCCESS

    channel = replace(old.channel, send=send)
    old = replace(old, channel=channel)
    message = build_simple_message("first", "msg")
    try:
        assert worker.add_task(old, message, request_id="one")
        assert entered.wait(3)
        assert worker.add_task(old, replace(message, title="second"), request_id="two")
        save_values({cfg.Notice_Webhook_url: "https://new.invalid"})
        (new,) = enabled_destinations()
        assert worker.add_task(
            replace(new, channel=channel),
            replace(message, title="third"),
            request_id="three",
        )
        assert not worker.is_idle() and not worker.wait_until_idle(0.01)
        assert not worker.stop(10)
        assert not worker.add_task(new, message, request_id="rejected")
    finally:
        gate.set()
        assert worker.stop(3000)
    QApplication.processEvents()
    assert worker.is_idle() and worker.wait_until_idle(0.01)
    assert worker.stop(100)
    assert finished == ["one", "two", "three"]
    assert delivered == [
        ("http://old.invalid", "first"),
        ("http://old.invalid", "second"),
        ("https://new.invalid", "third"),
    ]
    assert not worker.add_task(old, message)


def test_stopping_before_first_job_closes_admission(host):
    save_values(
        {cfg.Notice_Webhook_status: True, cfg.Notice_Webhook_url: "http://test.invalid"}
    )
    (target,) = enabled_destinations()
    worker = notice.NoticeSendThread()
    assert worker.stop()
    assert not worker.add_task(target, build_simple_message("title", "body"))
    assert worker.is_idle() and not worker.isRunning()
