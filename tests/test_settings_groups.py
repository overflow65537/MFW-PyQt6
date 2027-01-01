"""Settings are repeatable views. Never touch real preferences, hooks or channels."""

import asyncio
from unittest.mock import Mock, patch

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QWidget

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.utils.hotkey_manager import GlobalHotkeyManager
from app.utils.notice import NoticeSendThread
from app.utils.notice_content import build_simple_message
from app.utils.notice_settings import CHANNELS, Destination
from app.view.setting_interface.setting_interface import SettingInterface
from app.view.setting_interface.widget.notice_type import BaseNoticeType


@pytest.fixture
def preferences(editor, monkeypatch, tmp_path):
    file = tmp_path / "config" / "config.json"
    monkeypatch.setattr(cfg._cfg, "file", file)
    values = {
        cfg.proxy: 0,
        cfg.http_proxy: "http-address",
        cfg.socks5_proxy: "socks-address",
        cfg.start_task_shortcut: "ctrl+f1",
        cfg.stop_task_shortcut: "alt+f1",
        cfg.run_after_startup: False,
        cfg.multi_resource_adaptation: False,
        cfg.multi_instance_enabled: False,
        cfg.telemetry_enabled: True,
        cfg.Mcdk: "",
        cfg.cdk_expired_time: -1,
        cfg.force_github: False,
        cfg.github_api_key: "",
    }
    old = {key: cfg.get(key) for key in values}
    for key, value in values.items():
        cfg.set(key, value, save=False)
    monkeypatch.setattr("maa.library.Library.version", lambda: "test")
    cfg.save()
    yield file
    for key, value in old.items():
        cfg.set(key, value, save=False)


@pytest.fixture
def shortcuts(preferences, monkeypatch):
    backend = Mock()
    backend.add_hotkey.side_effect = lambda key, *_args, **_kwargs: f"registered {key}"
    monkeypatch.setattr("app.utils.hotkey_manager.keyboard", backend)
    loop = asyncio.new_event_loop()
    manager = GlobalHotkeyManager(loop)
    try:
        yield manager, backend
    finally:
        manager.shutdown()
        loop.close()


@pytest.fixture
def make_page(editor, shortcuts):
    pages = []

    def build():
        page = SettingInterface(editor[0], hotkeys=shortcuts[0])
        pages.append(page)
        return page

    yield build
    for page in pages:
        page.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_creation_and_rebuild_never_persist_and_recover_values(preferences, make_page):
    before = preferences.read_bytes()
    with patch.object(cfg, "save", wraps=cfg.save) as save:
        page = make_page()
        assert preferences.read_bytes() == before
        save.assert_not_called()
        proxy = page.network.proxy
        assert proxy.input.text() == "http-address"
        proxy.combobox.setCurrentIndex(1)
        assert save.call_count == 1
        assert proxy.input.text() == "socks-address"
        proxy.input.setText("changed")
        assert cfg.get(cfg.socks5_proxy) == "changed"
        assert cfg.get(cfg.http_proxy) == "http-address"
        page.startup.run_after_startup.setChecked(True)
        assert cfg.get(cfg.run_after_startup)
        save.reset_mock()
        rebuilt = make_page()
        save.assert_not_called()
        assert rebuilt.startup.run_after_startup.isChecked()
        assert rebuilt.network.proxy.combobox.currentIndex() == 1
        assert rebuilt.network.proxy.input.text() == "changed"


def test_only_startup_migrates_a_plaintext_github_key(preferences, make_page):
    from app.desktop.update_state import migrate_github_token
    from app.utils.crypto import crypto_manager

    cfg.set(cfg.github_api_key, "legacy-fixture")
    with patch.object(cfg, "save", wraps=cfg.save) as save:
        assert (
            make_page().network.github_api_key_card.lineEdit.text() == "legacy-fixture"
        )
        save.assert_not_called()
        migrate_github_token()
        assert cfg.get(cfg.github_api_key) != "legacy-fixture"
        assert (
            crypto_manager.decrypt_text(cfg.get(cfg.github_api_key)) == "legacy-fixture"
        )
        migrate_github_token()
        assert (
            make_page().network.github_api_key_card.lineEdit.text() == "legacy-fixture"
        )
        save.assert_called_once()


def test_runtime_policy_is_refreshed_on_new_page_and_after_release(
    editor, preferences, make_page
):
    c = editor[0]
    with patch.object(c._instances, "running", return_value=["B"]):
        page = make_page()
        assert not page.compatibility.multi_instance_card.isEnabled()
        assert not page.compatibility.multi_resource_adaptation_card.isEnabled()
    c.view_signals.runtime_state_changed.emit("B", "idle")
    assert page.compatibility.multi_instance_card.isEnabled()
    assert page.compatibility.multi_resource_adaptation_card.isEnabled()
    cfg.set(cfg.multi_resource_adaptation, True)
    c.view_signals.resources_enabled.emit()
    for view in (page, make_page()):
        assert not view.network.reset_resource_card.isEnabled()
        assert view.compatibility.multi_resource_adaptation_card.isChecked()
        assert not view.compatibility.multi_resource_adaptation_card.isEnabled()
        assert view.header.resource_name_label.text() == "MFW-ChainFlow Assistant"


def test_policy_follows_the_resource_without_altering_saved_choice(editor, make_page):
    c = editor[0]
    with patch.object(c, "is_telemetry_forced_disabled", return_value=True):
        page = make_page()
        assert not page.privacy.telemetry_card.isEnabled()
        assert cfg.get(cfg.telemetry_enabled)
    with patch.object(c, "is_telemetry_forced_disabled", return_value=False):
        assert c.select_config("B")
        QApplication.processEvents()
        assert page.privacy.telemetry_card.isEnabled()
        assert page.header.resource_name_label.text() == "project B"


def test_denied_permission_disables_both_fields(shortcuts, make_page):
    manager, backend = shortcuts
    with patch.object(manager, "check_permission", return_value=False):
        group = make_page().shortcuts
        assert not group.start_shortcut_card.isEnabled()
        assert not group.stop_shortcut_card.isEnabled()
        backend.add_hotkey.assert_not_called()


def test_one_change_replaces_only_its_hook_and_conflicts_rollback(shortcuts, make_page):
    manager, backend = shortcuts
    assert manager.setup(Mock(), Mock())
    group = make_page().shortcuts
    start = group.start_shortcut_card.lineEdit
    stop = group.stop_shortcut_card.lineEdit
    backend.reset_mock()
    start.setText("alt+F3")
    start.editingFinished.emit()
    start.editingFinished.emit()
    backend.add_hotkey.assert_called_once()
    backend.remove_hotkey.assert_called_once_with("registered ctrl+f1")
    assert cfg.get(cfg.start_task_shortcut) == "ctrl+alt+f3"
    stop.setText("ctrl+f3")
    stop.editingFinished.emit()
    assert cfg.get(cfg.stop_task_shortcut) == "alt+f1"
    assert stop.text() == "f1"
    assert backend.add_hotkey.call_count == 1
    backend.add_hotkey.side_effect = ValueError("reserved")
    stop.setText("f5")
    stop.editingFinished.emit()
    assert cfg.get(cfg.stop_task_shortcut) == "alt+f1"
    assert stop.text() == "f1"
    assert backend.remove_hotkey.call_count == 1


def test_failed_save_removes_candidate_hook_and_keeps_active_one(shortcuts, make_page):
    manager, backend = shortcuts
    manager.setup(Mock(), Mock())
    start = make_page().shortcuts.start_shortcut_card.lineEdit
    with patch.object(cfg, "save", side_effect=OSError("full")):
        start.setText("f10")
        start.editingFinished.emit()
    assert start.text() == "f1"
    assert cfg.get(cfg.start_task_shortcut) == "ctrl+f1"
    backend.remove_hotkey.assert_called_once_with("registered ctrl+f10")


def test_test_notification_completes_only_for_its_own_request(preferences, monkeypatch):
    parent = QWidget()
    sender = NoticeSendThread()
    submit = Mock(return_value=True)
    monkeypatch.setattr(sender, "add_task", submit)
    monkeypatch.setattr(
        "app.view.setting_interface.widget.notice_type.send_thread", sender
    )
    box = BaseNoticeType(parent, CHANNELS[0])
    box.inputs["url"].setText("https://oapi.dingtalk.com/robot/mock")
    box.on_test()
    request_id = submit.call_args.kwargs["request_id"]
    assert request_id and not box.testButton.isEnabled()
    sender.test_finished.emit("other")
    assert not box.testButton.isEnabled()
    sender.test_finished.emit(request_id)
    assert box.testButton.isEnabled()
    submit.return_value = False
    report = Mock()
    signalBus.info_bar_requested.connect(report)
    try:
        box.on_test()
        assert box.testButton.isEnabled()
        assert report.call_args.args[0] == "warning"
    finally:
        signalBus.info_bar_requested.disconnect(report)
        parent.deleteLater()


def test_retired_hooks_cannot_replay_or_dispatch_after_exit(shortcuts):
    manager, backend = shortcuts
    start, stop = Mock(), Mock()
    manager.setup(start, stop)
    old = backend.add_hotkey.call_args_list[0].args[1]
    old()
    assert manager.change("start", "ctrl+f5") == "saved"
    current = backend.add_hotkey.call_args.args[1]
    current()
    manager._loop.run_until_complete(asyncio.sleep(0))
    start.assert_called_once_with()
    current()
    manager.shutdown()
    manager._loop.run_until_complete(asyncio.sleep(0))
    start.assert_called_once_with()
    stop.assert_not_called()


@pytest.mark.parametrize("invalid", ["unknown", None, {}])
def test_notification_worker_rejects_invalid_destination(preferences, invalid):
    sender = NoticeSendThread()
    payload = build_simple_message("test", "offline")
    assert not sender.add_task(invalid, payload, request_id="invalid")
    assert not sender.isRunning()
    assert sender.is_idle()


def test_notification_worker_reports_failures_and_releases_queue(preferences):
    import threading
    from dataclasses import replace

    sender = NoticeSendThread()
    pending = threading.Event()
    release = threading.Event()
    completed = []
    sender.test_finished.connect(completed.append)

    def failing_send(*_):
        pending.set()
        release.wait(3)
        raise OSError("offline")

    endpoint = Destination(replace(CHANNELS[0], send=failing_send), {})
    payload = build_simple_message("test", "offline")
    try:
        assert sender.add_task(endpoint, payload, request_id="first")
        assert pending.wait(3)
        assert not sender.is_idle()
        release.set()
        assert sender.wait_until_idle(3)
    finally:
        release.set()
        assert sender.stop(3000)
    QApplication.processEvents()
    assert completed == ["first"]
    assert not sender.add_task(endpoint, payload, request_id="late")


def test_header_buttons_have_clear_icon_spacing_and_no_idle_frame(make_page):
    page = make_page()
    page.resize(1170, 760)
    page.show()
    QApplication.processEvents()
    header = page.header

    # Test the first paint. A theme change can replace a conflicting stylesheet.
    def check_button(button):
        button.clearFocus()
        image = QImage(button.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        # Leave the icon slot empty so any text or border painted there is visible.
        icons = []
        with patch.object(
            button, "_drawIcon", lambda icon, painter, rect: icons.append(rect)
        ):
            button.render(image, QPoint(), renderFlags=QWidget.RenderFlag.DrawChildren)
        assert len(icons) == 1
        ink = [
            x
            for x in range(image.width())
            if any(image.pixelColor(x, y).alpha() for y in range(image.height()))
        ]
        assert ink and ink[0] >= icons[0].right() + 4, button.text()
        assert ink[-1] < button.width() - 4, button.text()

    check_button(header.license_button)
    check_button(header.github_button)
    check_button(header.update_button)
    check_button(header.update_log_button)


def test_progress_belongs_to_active_operation(editor, make_page, tmp_path):
    from dataclasses import replace
    from unittest.mock import PropertyMock

    from app.desktop.contracts import (
        UpdateKind,
        UpdateProgress,
        UpdateSource,
        UpdateTarget,
    )
    from app.widget.motion import preferences as visual_preferences

    page = make_page()
    page.resize(1170, 760)
    page.show()
    QApplication.processEvents()
    header = page.header
    progress = header.progress_bar
    stack = header.progress_stack
    label = header.progress_info_label
    updates = editor[0].updates
    first = UpdateTarget(
        "first",
        UpdateSource.MANUAL,
        UpdateKind.APPLICATION,
        "A",
        "app",
        tmp_path,
        "",
        "",
    )
    second = replace(first, operation_id="next", kind=UpdateKind.PROJECT)
    mb = 1024 * 1024

    with patch.object(
        type(updates), "progress_snapshot", new_callable=PropertyMock
    ) as rows:

        def show(*states):
            rows.return_value = states
            updates.changed.emit()

        show(UpdateProgress(first))
        assert label.text() == header.update_model.application.text
        assert progress.maximum() == 0 and progress.fill.value == 0
        assert header.update_button.isEnabled()

        show(UpdateProgress(first, active=True, received=mb))
        assert label.text().startswith("1.00/-- MB")
        assert progress.maximum() == 0 and progress.fill.value == 0
        show(UpdateProgress(first, active=True, received=3 * mb, total=4 * mb))
        assert progress.value() == 75 and label.text().startswith("3.00/4.00 MB")
        if not visual_preferences().reduced:
            progress.fill.setCurrentTime(100)
            assert 0.25 < progress.fill.value < 0.75
        show(UpdateProgress(first, active=True, received=3 * mb, total=12 * mb))
        assert progress.value() == 25 and progress.fill.value <= 0.25

        header._speed = 123456
        show(UpdateProgress(first, active=True, attempt=2))
        assert header._speed == 0 and header._last_downloaded_bytes == 0
        assert progress.fill.value == 0 and progress.maximum() == 0
        assert label.text().startswith("0.00/-- MB")

        show(UpdateProgress(first, active=True, cancelling=True, attempt=2))
        assert label.text() == header.update_model.application.text
        assert not header.update_button.isEnabled()
        show()
        assert stack.currentWidget() is header.progress_placeholder
        assert not label.text()
        show(UpdateProgress(second, active=True, received=mb, total=8 * mb))
        progress.fill.finished.emit()
        assert stack.currentWidget() is header.progress_content_widget
        assert (
            label.text().startswith("1.00/8.00 MB") and header.update_button.isEnabled()
        )
        assert progress.fill.value <= 0.125
        try:
            visual_preferences().set_static(True)
            show(UpdateProgress(second, active=True, received=8 * mb, total=8 * mb))
            assert progress.fill.value == 1 and progress.value() == 100
            assert header._shown_operation == second
            assert stack.currentWidget() is header.progress_content_widget
            show()
            assert progress.fill.value == 0 and not label.text()
        finally:
            visual_preferences().set_static(False)


def test_pending_maintenance_and_error_delivery_are_explicit(
    editor, make_page, tmp_path
):
    import json
    from zipfile import ZipFile

    from app.utils.local_update import stage_local_update_package

    path = tmp_path / "ready.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("MFW.exe", b"package")
    pending = stage_local_update_package(path)
    assert pending is not None
    meta = pending.parent / "update_metadata.json"
    meta.write_text(json.dumps({"attempts": 2, "package_name": pending.name}))
    error = tmp_path / "update/update_error.json"
    error.write_text(json.dumps({"error": "installer failed"}))
    updates = editor[0].updates
    notices = []
    updates.notice.connect(lambda *args: notices.append(args))
    for page in (make_page(), make_page()):
        page.header._render_updates()
        assert updates.pending() is None
        assert pending.exists() and meta.exists() and error.exists()
    assert not notices
    assert updates.refresh_pending(startup=True) is None
    assert not pending.exists() and not error.exists() and not meta.exists()
    updates.refresh_pending(startup=True)
    assert [level for level, _ in notices] == ["error", "warning"]
    assert notices[0][1] == "installer failed"
    stage_local_update_package(path)
    assert updates.refresh_pending().package == pending
    assert updates.pending().package == pending
    assert page.header.update_button.text() == make_page().header.update_button.text()


def test_expired_cdk_remains_visible_when_settings_reopen(
    editor, make_page, monkeypatch, preferences
):
    from app.desktop.contracts import (
        CdkState,
        CdkStatus,
        UpdateKind,
        UpdateOutcome,
        UpdateResult,
        UpdateSource,
        UpdateTarget,
    )
    from app.desktop.update_request import prepare_request
    from app.presentation.updates import cdk_message

    monkeypatch.setattr(
        "app.desktop.update_request.crypto_manager.decrypt_payload",
        lambda value: value.encode(),
    )
    cfg.set(cfg.multi_resource_adaptation, True, save=False)
    cfg.set(cfg.Mcdk, "fixture", save=False)
    state = editor[0].updates.state
    target = UpdateTarget(
        "id",
        UpdateSource.CHECK,
        UpdateKind.APPLICATION,
        "A",
        "app",
        preferences.parent,
        "MFW-PyQt6",
        "v1",
    )
    request = prepare_request(target, {}, revision=state.revision)

    def publish(status, expires=None):
        value = CdkStatus(state.revision, "MFW-PyQt6", status, expires=expires)
        state.record(
            request, UpdateResult(target, UpdateOutcome.CURRENT, cdk_status=value)
        )
        return value

    page = make_page()
    card = page.network.MirrorCard
    published = publish(CdkState.MISMATCH)
    assert card.bodyLabel.text() == cdk_message(published)
    assert "MFW-PyQt6" in card.bodyLabel.text()
    publish(CdkState.VALID, expires=100)
    with patch.object(cfg, "set", wraps=cfg.set) as write:
        for rendered in (card, make_page().network.MirrorCard):
            for _ in range(3):
                rendered._refresh_remaining_time()
                assert rendered.bodyLabel.text() == rendered.tr("Expired")
        write.assert_not_called()
    assert cfg.get(cfg.cdk_expired_time) == 100
    cfg.set(cfg.Mcdk, "replacement", save=False)
    assert cfg.get(cfg.cdk_expired_time) == -1
    assert card.bodyLabel.text() != card.tr("Expired")


def test_long_cdk_status_keeps_input_and_about_button_separate(preferences):
    from qfluentwidgets import FluentIcon

    from app.desktop.contracts import CdkState, CdkStatus
    from app.view.setting_interface.widget.line_edit_card import MirrorCdkLineEditCard

    card = MirrorCdkLineEditCard(
        FluentIcon.APPLICATION, "MirrorChyan CDK", content="Optional"
    )
    try:
        card.resize(820, 70)
        card.show()
        rid = "long-resource-name-" * 8
        card.show_status(CdkStatus(0, rid, CdkState.MISMATCH))
        QApplication.processEvents()
        assert rid in card.bodyLabel.toolTip()
        assert card.bodyLabel.accessibleName() == card.bodyLabel.text()
        assert card.bodyLabel.geometry().right() < card.lineEdit.x()
        assert card.lineEdit.geometry().right() < card.button.x()
        assert card.button.geometry().right() < card.width()
    finally:
        card.close()
        card.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_manual_cdk_entry_without_a_rid_keeps_the_editor_open(make_page):
    from app.utils.crypto import crypto_manager

    card = make_page().network.MirrorCard
    assert not card.lineEdit.isEnabled()
    card.button.rightClicked.emit()
    card.lineEdit.setText("first")
    assert card.lineEdit.isEnabled()
    card.lineEdit.setText("first-and-second")
    assert crypto_manager.decrypt_text(cfg.get(cfg.Mcdk)) == "first-and-second"
    cfg.set(cfg.force_github, True, save=False)
    assert not card.lineEdit.isEnabled() and not card.lineEdit.text()


def test_force_github_persists_and_rebuilding_settings_does_not_decrypt(
    editor, make_page, monkeypatch
):
    cfg.set(cfg.multi_resource_adaptation, True, save=False)
    cfg.set(cfg.force_github, True, save=False)
    cfg.set(cfg.Mcdk, "fixture", save=False)
    decrypt = Mock(return_value=b"fixture")
    monkeypatch.setattr(
        "app.desktop.update_request.crypto_manager.decrypt_payload", decrypt
    )
    for page in (make_page(), make_page()):
        assert page.network.force_github.isChecked()
        page.network.MirrorCard.button.rightClicked.emit()
        assert not page.network.MirrorCard.lineEdit.isEnabled()
        assert not page.network.MirrorCard.lineEdit.text()
    decrypt.assert_not_called()
    cfg.set(cfg.force_github, False, save=False)
    assert page.network.MirrorCard.lineEdit.text() == "fixture"
    cfg.set(cfg.force_github, True, save=False)
    assert not page.network.MirrorCard.lineEdit.text()
    assert cfg.get(cfg.Mcdk) == "fixture"
