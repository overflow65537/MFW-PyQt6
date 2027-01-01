"""Exercise reusable widgets without a window, service coordinator or device."""

from unittest.mock import patch

import pytest
from PySide6.QtCore import QEvent, QSignalBlocker
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QWidget

from app.utils.markdown_helper import remote_image_cache
from app.widget.notice_message import DelayedCloseNoticeMessageBox, NoticeMessageBox
from app.widget.path_line_edit import PathLineEdit


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window.resize(820, 560)
    window.show()
    yield window
    window.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_path_field_blocks_initialization_and_emits_once_per_edit(host):
    field = PathLineEdit(host, "Scripts (*.bat)")
    received = []
    field.textChanged.connect(received.append)
    with QSignalBlocker(field):
        field.setText("persisted")
    assert field.text() == "persisted" and not received
    field.setText("typed")
    assert received == ["typed"]
    field.line_edit.setText("changed")
    assert received == ["typed", "changed"]


def test_path_picker_ignores_cancel_and_results_after_rebinding(host):
    field = PathLineEdit(host, "Scripts (*.bat)")
    received = []
    field.textChanged.connect(received.append)
    with patch.object(QFileDialog, "open", autospec=True) as opened:
        field.browse_button.click()
        field.browse_button.click()
        assert opened.call_count == 1
        first = field.findChild(QFileDialog)
        assert first is not None
        assert first.nameFilters() == ["Scripts (*.bat)"]
        first.finished.emit(QDialog.DialogCode.Rejected)
        assert not field.text() and not received
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        field.browse_button.click()
        second = field.findChild(QFileDialog)
        assert second is not None
        with QSignalBlocker(field):
            field.setText("other config")
        second.fileSelected.emit("stale")
        assert field.text() == "other config" and not received
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        field.browse_button.click()
        third = field.findChild(QFileDialog)
        assert third is not None
        third.fileSelected.emit("picked")
        third.finished.emit(QDialog.DialogCode.Accepted)
        assert received == ["picked"]


def test_empty_notice_can_open_in_small_window(host):
    box = NoticeMessageBox(host, "News", {})
    box.open()
    QApplication.processEvents()
    assert box.text.text()
    assert box.widget.width() < host.width() and box.widget.height() < host.height()


def test_same_heading_keeps_both_sections_and_refreshes_only_selected_image(
    host, tmp_path
):
    url = "https://example.invalid/one.png"
    with patch(
        "app.widget.notice_message.render_markdown",
        side_effect=lambda text, **kwargs: text,
    ) as render:
        box = NoticeMessageBox(
            host, "News", [("A", url), ("A", "second")], base_path=tmp_path
        )
        assert url in box.text.text()
        render.assert_called_once_with(url, base_path=tmp_path)
        remote_image_cache.image_cached.emit(url)
        assert render.call_count == 2
        box.index.index_cards[1].clicked.emit()
        assert "second" in box.text.text()
        remote_image_cache.image_cached.emit(url)
        assert render.call_count == 3


def test_five_second_guard_applies_to_open_and_reopen(host):
    box = DelayedCloseNoticeMessageBox(host, "News", {"A": "hello"})
    box.open()
    assert not box.button_cancel.isEnabled()
    assert not box.button_yes.isEnabled()
    box.reject()
    assert box.isVisible()
    box._enable_close()
    assert box.button_cancel.isEnabled()
    box.hide()
    box.show()
    assert not box.button_cancel.isEnabled()
    assert box._delay_timer.isActive()
    box.hide()
    assert not box._delay_timer.isActive() and not box._countdown_timer.isActive()
