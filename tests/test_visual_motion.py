"""Motion is a view concern. Exercise it without configuration writes or a real device."""

from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QSignalSpy, QTest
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


def test_list_titles_fit_the_toolbar_without_cutting_off_glyphs(surface):
    from app.view.task_interface.components.list_tool_bar_widget import (
        BaseListToolBarWidget,
    )

    bar = BaseListToolBarWidget(Mock(), surface)
    label = bar.selection_title
    bar.selection_title_row.removeWidget(label)

    def render(height):
        label.resize(280, height)
        image = QImage(label.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        label.render(image, QPoint(), renderFlags=QWidget.RenderFlag.DrawChildren)
        return image

    # Adding space on both sides must not reveal any previously clipped strokes.
    for title in (
        "配置选择",
        "任务信息",
        "Configuration Selection",
        "Task Information",
    ):
        bar.set_title(title)
        compact = render(bar.title_bar.height())
        roomy = render(compact.height() + 24)
        assert compact.copy(0, -12, roomy.width(), roomy.height()) == roomy, title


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


def test_task_and_config_selection_follow_theme_color(editor, surface):
    from qfluentwidgets import setThemeColor

    from app.common.config import cfg
    from app.view.task_interface.components import list_widget as lists
    from app.widget.visual import accent

    services, _, _ = editor
    tasks = lists.TaskDragListWidget(services, surface)
    configs = lists.ConfigListWidget(services, surface)
    original = cfg.get(cfg.themeColor)
    try:
        for color in ("#fff72f", "#009faa"):
            setThemeColor(QColor(color), save=False)
            for view in (tasks, configs):
                assert view.delegate.lightCheckedColor == accent()
                assert view.delegate.darkCheckedColor == accent()
    finally:
        setThemeColor(original, save=False)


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


@pytest.mark.parametrize("millis", [0, 149, 150, 151, 1000, 4000])
def test_skeleton_deadline_and_late_delivery(surface, millis):
    from app.widget.loading import LoadingFeedback

    now = 0.0
    feedback = LoadingFeedback(surface, clock=lambda: now)
    feedback.begin()
    now = millis / 1000
    feedback.refresh()
    assert feedback.showing == (millis >= 150)
    if millis > 3500:
        assert feedback.sweep.state() == feedback.sweep.State.Stopped
    surface.hide()
    assert not feedback.showing and not feedback.delay.isActive()
    surface.show()
    assert feedback.showing == (millis >= 150)
    preferences().set_static(True)
    assert feedback.sweep.state() == feedback.sweep.State.Stopped
    feedback.end()
    now += 10
    feedback.refresh()
    assert not feedback.delay.isActive()
    assert not feedback.showing


def test_skeleton_uses_real_row_heights_and_skips_old_target(
    editor, surface, monkeypatch
):
    from app.core.item import TaskItem
    from app.view.task_interface.components.list_widget import TaskDragListWidget

    services, repo, _ = editor
    tasks = [TaskItem("Daily", f"row-{i}", True, {}) for i in range(18)]
    assert services.tasks.insert(services.tasks.target, tasks, after="T")
    QApplication.processEvents()
    batches = []
    monkeypatch.setattr(TaskDragListWidget, "_BATCH_SECONDS", 0)
    monkeypatch.setattr(
        TaskDragListWidget,
        "_queue_batch",
        lambda self, generation: batches.append(generation),
    )
    rows = TaskDragListWidget(services, surface)
    rows.setGeometry(0, 0, 350, 120)
    rows.show()
    QApplication.processEvents()
    generation = batches.pop()
    before = repo.load_config("A")
    assert not rows.dragEnabled()
    assert all(rows.itemWidget(rows.item(i)) is None for i in range(rows.count()))
    assert rows.item(0).flags() == Qt.ItemFlag.NoItemFlags
    assert rows.item(0).sizeHint().height() == 44
    scroll = rows.verticalScrollBar()
    end = scroll.maximum()
    scroll.setValue(end)
    index = rows._visible_rows()[0]
    assert index > 0
    rows._loading.begin(started=rows._loading.clock() - 1)
    assert rows._loading.showing and not rows.grab().isNull()
    rows._render_pending_task(generation)
    assert rows.itemWidget(rows.item(index)) is not None
    assert rows.itemWidget(rows.item(0)) is None
    rows.select_all()
    assert not rows._bulk_toggle_queue
    assert scroll.maximum() == end
    assert services.select_config("B")
    assert services.select_config("A")
    QApplication.processEvents()
    assert rows.rows.current
    assert rows._list_render_generation > generation
    rows._render_pending_task(generation)
    assert not rows._task_widgets
    while rows._loading_tasks:
        rows._render_pending_task(rows._list_render_generation)
    assert rows.dragEnabled() and not rows.signalsBlocked()
    assert not rows._loading.showing
    assert rows.rows.visible_ids == [r.item_id for r in rows._collect_task_items()]
    assert all(w.target == services.tasks.target for w in rows._task_widgets.values())
    assert repo.load_config("A") == before


def test_feedback_survives_viewport_replacement(surface):
    from PySide6.QtWidgets import QListWidget

    from app.widget.loading import LoadingFeedback

    view = QListWidget(surface)
    view.show()
    pulse = Transition(view)
    loading = LoadingFeedback(view)
    loading.begin(loading.clock() - 0.2)
    view.setViewport(QWidget())
    QApplication.processEvents()
    pulse.to(1)
    pulse.settle()
    assert pulse.value == 1
    loading.end()
    assert not loading.showing


def test_new_generation_ignores_late_batch_and_failed_switch(editor, surface):
    from app.view.task_interface.components.list_widget import TaskDragListWidget

    services, _, _ = editor
    rows = TaskDragListWidget(services, surface)
    rows.show()
    for _ in range(50):
        if not rows._loading_tasks:
            break
        QTest.qWait(5)
    first = rows._task_widgets["T"]
    assert not services.select_config("not-a-config")
    QApplication.processEvents()
    assert first is rows._task_widgets["T"] and rows.rows.current
    rows.update_list()
    generation = rows._list_render_generation
    rows.update_list()
    rows._render_pending_task(generation)
    assert not rows._task_widgets
    assert not rows.signalsBlocked()
    assert not rows.dragEnabled()
    assert not rows._loading.showing


def test_list_deadline_includes_background_config_prepare(editor, surface, monkeypatch):
    from app.view.task_interface.components import list_widget as lists

    services, _, _ = editor
    rows = lists.TaskDragListWidget(services, surface)
    picker = lists.ConfigListWidget(services, surface)
    picker.selection_committed.connect(rows.selection_committed)
    rows.show()
    rows.resize(310, 160)
    now = rows._loading.clock()
    committed = QSignalSpy(picker.selection_committed)
    monkeypatch.setattr(lists, "monotonic", lambda: now - 1.0)
    picker._on_item_selected_to_service("B")
    monkeypatch.setattr(lists, "monotonic", rows._loading.clock)
    assert services.configs.current_config_id == "A"
    assert committed.wait(3000)
    assert services.configs.current_config_id == "B"
    QApplication.processEvents()
    assert rows.rows.target == services.tasks.target
    assert rows._request_started == now - 1.0
    assert rows._loading.showing
    picker._on_item_selected_to_service("B")
    assert rows._selection is None


def test_reversing_children_drops_old_hide_and_static_fill_settles(surface):
    from PySide6.QtWidgets import QLabel, QVBoxLayout

    from app.view.task_interface.components.option_framework.animations import (
        HeightAnimator,
    )

    target = QWidget(surface)
    QVBoxLayout(surface).addWidget(target)
    QVBoxLayout(target).addWidget(QLabel("Content"))
    target.hide()
    animator = HeightAnimator(target)
    hidden = []

    def change(visible, animate=True):
        animator.set_expanded(
            visible, animate=animate, on_hidden=lambda: hidden.append(True)
        )

    change(True)
    if not preferences().reduced:
        animator._animation.setCurrentTime(20)
        assert target.maximumHeight() >= target.sizeHint().height() * 0.20
    animator._animation.setCurrentTime(110)
    QApplication.processEvents()
    assert target.height() > 0
    change(False)
    animator._animation.setCurrentTime(50)
    change(True)
    preferences().set_static(True)
    assert target.isVisible() and target.isEnabled()
    assert target.maximumHeight() == 16777215
    assert not hidden
    change(False)
    assert target.isHidden() and hidden == [True]
    preferences().set_static(False)
    change(True, False)
    QApplication.processEvents()
    assert target.height() > 0
    change(False)
    change(True, False)
    QApplication.processEvents()
    assert hidden == [True] and target.isVisible()
    assert animator._animation.state() == animator._animation.State.Stopped


def test_description_interruption_resize_and_late_image_respect_drag(surface):
    from PySide6.QtWidgets import QLabel, QSplitter

    from app.view.task_interface.animations.optionwidget import (
        DescriptionTransitionAnimator,
    )

    splitter = QSplitter(Qt.Orientation.Vertical, surface)
    splitter.resize(330, 460)
    splitter.addWidget(QWidget())
    section = QWidget()
    splitter.addWidget(section)
    label = QLabel("Details", section)
    label.setWordWrap(True)
    splitter.show()
    QApplication.processEvents()
    animator = DescriptionTransitionAnimator(splitter, section, label)
    animator.set_visible_immediate(False)
    animator.expand()
    animator._size_animation.setCurrentTime(120)
    animator.collapse()
    animator.expand()
    preferences().set_static(True)
    assert section.isVisible() and 0 < splitter.sizes()[1] <= splitter.height() / 2
    preferences().set_static(False)
    label.setText("Many details " * 150)
    animator.update_size()
    splitter.moveSplitter(210, 1)
    moved = splitter.sizes()
    label.setText("Loaded")
    animator.update_size()
    assert splitter.sizes() == moved
    animator.begin_selection()
    animator.update_size()
    splitter.resize(370, 430)
    assert splitter.sizes()[1] < moved[1]
    animator.collapse()
    splitter.hide()
    assert section.isHidden() and not animator.is_expanded()
    assert animator._size_animation.state() == animator._size_animation.State.Stopped


def test_task_status_is_idempotent_and_offscreen_rings_pause(surface):
    from qfluentwidgets import FluentIcon as FIF

    from app.core.item import TaskItem
    from app.presentation.task.task_list import task_row
    from app.view.task_interface.components.list_item import TaskListItem

    item = TaskListItem(task_row(TaskItem("Daily", "T", True, {}), {}), parent=surface)
    item.setGeometry(0, 0, 330, 44)
    item.show()
    item.update_status("running")
    QApplication.processEvents()
    ring = item._status_progress
    assert ring is not None
    assert ring.isVisible() and ring._spinning
    item.update_status("running")
    assert item._status_progress is ring
    item.move(0, 180)
    assert not ring._spinning
    item.move(0, 0)
    assert ring._spinning
    preferences().set_static(True)
    assert not ring._spinning and not ring.grab().isNull()
    preferences().set_static(False)
    assert ring._spinning
    surface.hide()
    assert not ring._spinning
    surface.show()
    item.update_status("completed", animate=False)
    icon = item._status_icon
    assert icon is not None
    assert icon._icon == FIF.ACCEPT and icon.emphasis.value == 0
    assert ring.isHidden() and not ring._active
    names = set()
    for status, glyph in [
        ("completed", FIF.ACCEPT),
        ("skipped", FIF.SKIP_FORWARD),
        ("failed", FIF.CLOSE),
        ("cancelled", FIF.CANCEL),
        ("restart_success", FIF.ROTATE),
        ("waiting", FIF.HISTORY),
    ]:
        item.update_status(status)
        assert item._status_icon is icon and icon._icon == glyph
        assert not icon.grab().isNull()
        assert item.status_widget.width() == item.status_widget.height() == 24
        assert item.status_widget.toolTip() == item.status_widget.accessibleName()
        names.add(item.status_widget.toolTip())
    assert len(names) == 6 and "" not in names
    item.update_status("")
    assert item.status_widget.isHidden()


def test_dialog_answer_is_immediate_during_entry_and_on_reuse(surface):
    from PySide6.QtWidgets import QDialog

    from app.widget.dialogs import MessageBox

    surface.resize(720, 450)
    dialog = MessageBox("Question", "Confirm", surface)
    answers = []
    dialog.finished.connect(answers.append)
    dialog.open()
    QApplication.processEvents()
    before = dialog.yesButton.geometry()
    assert dialog.yesButton.isVisible() and dialog.yesButton.isEnabled()
    if not preferences().reduced:
        assert dialog._shade is not None
        dialog._shade.setCurrentTime(70)
        assert dialog.yesButton.geometry() == before
    dialog.yesButton.click()
    dialog.reject()
    assert answers == [QDialog.DialogCode.Accepted] and not dialog.isVisible()
    preferences().set_static(True)
    dialog.open()
    QApplication.processEvents()
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert answers == [QDialog.DialogCode.Accepted, QDialog.DialogCode.Rejected]
    assert dialog.yesButton.geometry() == before


def test_static_infobar_preserves_reading_time_and_manual_close(surface):
    from app.widget.dialogs import InfoBar

    surface.resize(720, 430)
    preferences().set_static(True)
    closing = []
    timed = InfoBar.info("Title", "Message", duration=140, parent=surface)
    persistent = InfoBar.error("Title", "Error", duration=-1, parent=surface)
    timed.closedSignal.connect(lambda: closing.append("timed"))
    persistent.closedSignal.connect(lambda: closing.append("persistent"))
    QTest.qWait(25)
    assert timed.isVisible() and not closing
    assert timed.geometry().right() < surface.width()
    QTest.qWait(180)
    assert closing == ["timed"]
    assert persistent.isVisible()
    persistent.closeButton.click()
    assert closing == ["timed", "persistent"]


def test_stack_entry_never_moves_or_blocks_the_target(surface):
    from PySide6.QtWidgets import QPushButton
    from qfluentwidgets.window.stacked_widget import StackedWidget

    from app.view.main_window.navigation import WindowNavigation

    stack = surface.stackedWidget = StackedWidget(surface)
    stack.resize(400, 110)
    first, second = QWidget(), QWidget()
    button = QPushButton("Target", second)
    button.move(8, 8)
    stack.show()
    fired = []
    button.clicked.connect(lambda: fired.append(1))
    routes = WindowNavigation(surface, stack.setCurrentWidget)
    assert not stack.isAnimationEnabled()
    stack.addWidget(first)
    stack.addWidget(second)
    routes._pages = {"home": first, "task": second}
    routes.open_initial()
    routes.open(first)
    QApplication.processEvents()
    for _ in range(20):
        routes.open(second)
        assert stack.currentWidget() is second and second.y() == 0
        assert surface.childAt(button.mapTo(surface, button.rect().center())) is button
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        routes.open(first)
    assert len(fired) == 20
    preferences().set_static(True)
    routes.open(second)
    assert routes._arrival is not None
    assert routes._arrival.isHidden()
    assert stack.currentWidget() is second and second.y() == 0
