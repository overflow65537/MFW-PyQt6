"""Motion is a view concern. Exercise it without configuration writes or a real device."""

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from app.widget.motion import Transition, preferences
from app.widget.visual import CAPTION, SECONDARY, TEXT, _ink, luminance


@pytest.fixture
def surface():
    app = QApplication.instance() or QApplication([])
    widget = QWidget()
    widget.resize(480, 120)
    widget.show()
    app.processEvents()
    try:
        yield widget
    finally:
        preferences().set_static(False)
        widget.close()
        widget.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def contrast(a, b):
    lo, hi = sorted((luminance(a), luminance(b)))
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("dark", [True, False])
def test_text_and_accent_contrast(dark):
    backdrop = QColor("#313131" if dark else "#fbfcfd")
    for pair in (TEXT, SECONDARY, CAPTION):
        assert contrast(QColor(pair[dark]), backdrop) >= 4.5
    for theme in ("#ffffff", "#000000", "#009faa", "#fffcaa", "#1d0033", "#00ff00"):
        ink = QColor.fromRgb(_ink(QColor(theme).rgb(), dark))
        assert contrast(ink, backdrop) >= 3
        foreground = QColor("#101619" if dark else "#ffffff")
        assert contrast(ink.lighter(107), foreground) >= 4.5
        assert contrast(ink.darker(107), foreground) >= 4.5


def test_reverse_hide_and_static_settle_without_moving(surface):
    original = surface.geometry()
    transition = Transition(surface)
    transition.to(1)
    if not preferences().reduced:
        transition.setCurrentTime(45)
        current = transition.value
        assert 0 < current < 1
        transition.to(0)
        assert transition.value == pytest.approx(current)
    surface.hide()
    assert transition.state() == transition.State.Stopped
    surface.show()
    transition.to(1, start=0)
    preferences().set_static(True)
    assert transition.state() == transition.State.Stopped
    assert transition.value == 1
    transition.to(0)
    assert transition.value == 0 and surface.geometry() == original


def test_run_button_hit_focus_and_action_during_transition(surface):
    from app.view.task_interface.components.start_bar_widget import StartBarWidget

    bar = StartBarWidget(surface)
    bar.resize(440, 48)
    bar.show()
    button = bar.run_button
    button.setFocus(Qt.FocusReason.TabFocusReason)
    QApplication.processEvents()
    clicks = []
    button.clicked.connect(lambda: clicks.append(button.text()))
    initial = button.geometry()
    for static in (False, True):
        preferences().set_static(static)
        for stop in (True, False):
            label = "Stop" if stop else "Start"
            button.show_action(label, stop)
            assert button.stopping.goal == float(stop)
            assert button.geometry() == initial
            assert bar.childAt(button.mapTo(bar, button.rect().center())) is button
            QTest.keyClick(button, Qt.Key.Key_Space)
            assert clicks[-1] == label
            assert not button.grab().isNull()
    assert clicks == ["Stop", "Start"] * 2


def test_static_long_label_keeps_full_text_without_timer(surface):
    from app.widget.marquee_label import OptionLabel

    label = OptionLabel(parent=surface)
    label.setFixedSize(100, 25)
    label.show()
    text = "Very long option name " * 5
    label.setText(text)
    preferences().set_static(True)
    assert label.text() == text
    assert not label._tick_timer.isActive() and not label._pause_timer.isActive()
    assert not label.grab().isNull()
    label.hide()
    preferences().set_static(False)
    assert not label._tick_timer.isActive()
