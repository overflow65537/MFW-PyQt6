"""Links should follow the application theme and keep one activation handler."""

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QTextDocument
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QVBoxLayout, QWidget
from qfluentwidgets import qconfig

from app.utils import rich_text_helper as rich

LINK = '<a href="https://example.com/">Website</a>'


@pytest.fixture
def ui(monkeypatch):
    app = QApplication.instance() or QApplication([])
    panel = QWidget()
    box = QVBoxLayout(panel)
    edit = QLineEdit()
    label = QLabel()
    label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    box.addWidget(edit)
    box.addWidget(label)
    calls = []
    monkeypatch.setattr(rich, "open_external_link", calls.append)
    yield panel, label, edit, calls
    panel.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def link_format(label):
    doc = QTextDocument()
    doc.setHtml(label.text())
    return doc.find("Website").charFormat()


def test_links_follow_theme_without_replaying_stale_content(monkeypatch, ui):
    _, label, _, _ = ui
    monkeypatch.setattr(rich, "isDarkTheme", lambda: False)
    rich.apply_rich_text_html(label, LINK)
    light = label.text()
    assert link_format(label).foreground().color().lightness() < 90
    monkeypatch.setattr(rich, "isDarkTheme", lambda: True)
    qconfig.themeChangedFinished.emit()
    assert link_format(label).anchorHref() == "https://example.com/"
    assert link_format(label).foreground().color().lightness() > 150
    monkeypatch.setattr(rich, "isDarkTheme", lambda: False)
    qconfig.themeChangedFinished.emit()
    assert label.text() == light
    label.clear()
    qconfig.themeChangedFinished.emit()
    assert label.text() == ""


def test_label_rerender_does_not_duplicate_mouse_or_keyboard_activation(ui):
    panel, label, edit, calls = ui
    for _ in range(4):
        rich.apply_rich_text_html(label, LINK)
    panel.show()
    edit.setFocus()
    QApplication.processEvents()
    QTest.keyClick(edit, Qt.Key.Key_Tab)
    assert label.hasFocus()
    # Qt first focuses the text browser and then the individual anchors.
    if not label.hasSelectedText():
        QTest.keyClick(label, Qt.Key.Key_Tab)
    assert label.selectedText() == "Website"
    QTest.keyClick(label, Qt.Key.Key_Return)
    assert calls == ["https://example.com/"]
    QTest.mouseClick(label, Qt.MouseButton.LeftButton, pos=QPoint(9, 6))
    assert calls == ["https://example.com/"] * 2


def test_new_content_replaces_image_callback(ui):
    _, label, _, links = ui
    old, new = [], []
    html = '<a href="image:preview">Website</a>'
    rich.apply_rich_text_html(label, html, on_image_link=old.append)
    rich.apply_rich_text_html(label, html, on_image_link=new.append)
    label.linkActivated.emit("image:preview")
    assert not links and not old
    assert new == ["image:preview"]
