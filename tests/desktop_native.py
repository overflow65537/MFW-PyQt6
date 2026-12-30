"""Windows Qt rendering checks with no desktop capture, global input or screen changes."""

import asyncio
import math
from contextlib import contextmanager
from statistics import median
from time import perf_counter
from unittest.mock import patch

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt, QTimer, qVersion
from PySide6.QtGui import QColor, QMouseEvent, QPixmap
from PySide6.QtWidgets import QApplication


@contextmanager
def native_window(app):
    from app.view.main_window.main_window import MainWindow

    original = MainWindow.show

    def show(window):
        if not window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating):
            window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            window.setWindowFlag(Qt.WindowType.Tool)
            window.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus)
            window.setWindowFlag(Qt.WindowType.WindowTransparentForInput)
            window.setWindowOpacity(0)
            window.move(app.primaryScreen().availableGeometry().topLeft())
            # Tool windows can outlive the last visible window on Windows.
            timer = QTimer(window)

            def quit_after_shutdown():
                if not window.isVisible() and window.exit_flow.completed:
                    timer.stop()
                    app.quit()

            timer.timeout.connect(quit_after_shutdown)
            app.aboutToQuit.connect(timer.stop)
            timer.start(500)
        original(window)

    with patch.object(MainWindow, "show", show):
        yield


def _send(widget, kind, point=None):
    point = widget.rect().center() if point is None else point
    left = Qt.MouseButton.LeftButton
    nothing = Qt.MouseButton.NoButton
    event = QMouseEvent(
        kind,
        QPointF(point),
        QPointF(widget.mapToGlobal(point)),
        nothing if kind == QEvent.Type.MouseMove else left,
        nothing if kind == QEvent.Type.MouseButtonRelease else left,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(widget, event)


def _click(widget):
    _send(widget, QEvent.Type.MouseButtonPress)
    _send(widget, QEvent.Type.MouseButtonRelease)


def _stats(values):
    return {
        "n": len(values),
        "median": round(median(values), 2),
        "p95": sorted(values)[math.ceil(len(values) * 0.95) - 1],
        "max": max(values),
        "over_50": sum(v > 50 for v in values),
        "samples_ms": values,
    }


class _Paint(QObject):
    """Time delivered paints with changed visual state, never timer invocations."""

    def __init__(self, widget, changed):
        super().__init__()
        self.changed = changed
        self.samples = []
        self.widget = widget
        widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Paint and self.changed():
            self.samples.append(perf_counter())
        return False

    async def collect(self, n=1, timeout=2):
        try:
            async with asyncio.timeout(timeout):
                while len(self.samples) < n:
                    await asyncio.sleep(0.002)
        except TimeoutError as exc:
            raise AssertionError(
                f"Paint timeout: {self.widget}, {len(self.samples)}/{n}"
            ) from exc
        finally:
            self.widget.removeEventFilter(self)
        return self.samples


async def _first(widget, trigger, changed):
    watcher = _Paint(widget, changed)
    start = perf_counter()
    trigger()
    first = (await watcher.collect())[0]
    return round((first - start) * 1000, 2)


async def _frames(row):
    row.update_status("running")
    await asyncio.sleep(0.25)
    ring = row._status_progress
    assert ring._spinning
    last = None

    def changed():
        nonlocal last
        angles = ring.startAngle, ring.spanAngle
        if last == angles:
            return False
        last = angles
        return True

    try:
        times = await _Paint(ring, changed).collect(301, 15)
        return _stats([round((b - a) * 1000, 2) for a, b in zip(times, times[1:301])])
    finally:
        row.update_status("")


async def _measure(window, rows, reduced):
    task = window.pages.tasks
    panel = task.option_panel
    run = task.start_bar.run_button
    commands = []
    run.clicked.connect(lambda: commands.append(1))
    timing = {key: [] for key in ("press", "select", "page", "expand", "drag")}
    for _ in range(30):
        assert run.isEnabled()
        value = await _first(
            run,
            lambda: _send(run, QEvent.Type.MouseButtonPress),
            lambda: run.isDown() and run.feedback.value > 0,
        )
        _send(run, QEvent.Type.MouseButtonRelease, QPoint(-5, -5))
        timing["press"].append(value)
        await asyncio.sleep(0.125)
    assert not commands
    for i in range(30):
        task_id = ("T1", "T0")[i % 2]
        row = rows._task_widgets[task_id]
        value = await _first(
            rows.viewport(),
            lambda: _click(row.name_label),
            lambda: rows.itemWidget(rows.currentItem()) is row,
        )
        timing["select"].append(value)
        await asyncio.sleep(0.06)
        assert panel._displayed_task_id == task_id
    for i in range(30):
        page = (window.pages.schedule, task)[i % 2]
        button = window.navigationInterface.widget(page.objectName())
        value = await _first(page, lambda: _click(button), page.isVisible)
        timing["page"].append(value)
        await asyncio.sleep(0.07)

    option = panel.option_form_widget.option_items["mode"]
    combo = option.control_widget
    child = option.get_child_widgets_for_value("hidden")[0]
    for _ in range(30):
        value = await _first(
            child,
            lambda: combo.setCurrentIndex(1),
            lambda: child.isVisible() and not child.visibleRegion().isEmpty(),
        )
        timing["expand"].append(value)
        combo.setCurrentIndex(0)
        await asyncio.sleep(0.24)

    splitter = task.main_splitter
    handle = splitter.handle(1)
    initial = splitter.sizes()
    for i in range(30):
        start = handle.rect().center()
        x = handle.x()
        end = start + QPoint(16 if i % 2 else -16, 0)
        _send(handle, QEvent.Type.MouseButtonPress, start)
        value = await _first(
            handle,
            lambda: _send(handle, QEvent.Type.MouseMove, end),
            lambda: handle.x() != x,
        )
        _send(handle, QEvent.Type.MouseButtonRelease, start)
        timing["drag"].append(value)
        await asyncio.sleep(0.06)
    assert splitter.sizes() == initial
    result = {k: _stats(v) for k, v in timing.items()}
    if not reduced:
        result["frames"] = await _frames(rows._task_widgets["T0"])
    return result


async def _check_contrast(window, rows):
    from qfluentwidgets import Theme, setTheme, setThemeColor, themeColor

    from app.widget.visual import accent, luminance

    def contrast(c1, c2):
        low, high = sorted((luminance(c1), luminance(c2)))
        return (high + 0.05) / (low + 0.05)

    # The primary measurements are done. Exercise the full compositor path in
    # QWidget.grab() with synthetic wallpapers in the probe's temporary cwd.
    original = themeColor()
    label = rows._task_widgets["T0"].option_label
    samples = []
    try:
        for theme in (Theme.LIGHT, Theme.DARK):
            setTheme(theme, save=False)
            picture = QPixmap(64, 40)
            picture.fill(QColor("#ffffff" if theme == Theme.DARK else "#000000"))
            assert picture.save("background-test.png")
            window.background.load("background-test.png")
            for opacity in (0, 100):
                window.background.set_opacity(opacity)
                for rgb in ("#009faa", "#ffffff", "#000000"):
                    setThemeColor(QColor(rgb), save=False)
                    # Sample the first frame too. An old window color underneath
                    # the new text can disappear before the later sample.
                    for delay in (0, 0.1):
                        if delay:
                            await asyncio.sleep(delay)
                        for hover in (False, True):
                            rows._setHoverRow(rows.currentRow() if hover else -1)
                            rows._hover.settle()
                            frame = window.grab().toImage()
                            pos = label.mapTo(window, QPoint(label.width() - 12, 5))
                            bg = frame.pixelColor(pos * frame.devicePixelRatio())
                            fg = label.palette().windowText().color()
                            text, mark = contrast(bg, fg), contrast(bg, accent())
                            assert text >= 4.5 and mark >= 3, (
                                theme,
                                opacity,
                                rgb,
                                hover,
                                text,
                                mark,
                            )
                            samples.append(
                                [
                                    theme.name,
                                    delay,
                                    opacity,
                                    rgb,
                                    hover,
                                    bg.name(),
                                    fg.name(),
                                    round(text, 3),
                                    round(mark, 3),
                                ]
                            )
    finally:
        rows._setHoverRow(-1)
        setThemeColor(original, save=False)
        window.background.load("")
    return samples


async def exercise(app, window, rows):
    from qfluentwidgets import Theme, setTheme

    from app.widget.motion import preferences

    assert app.platformName() == "windows"
    setTheme(Theme.LIGHT, save=False)
    task = window.pages.tasks
    window.resize(1280, 760)
    window.routes.open(task)
    await asyncio.sleep(0.45)
    assert rows.select_item("T0")
    await asyncio.sleep(0.35)
    assert not window.isActiveWindow() and window.windowOpacity() == 0
    assert window.windowHandle().isExposed()
    result = {
        "qt": qVersion(),
        "screen_hz": window.screen().refreshRate(),
        "reduced": preferences().reduced,
        "timing": await _measure(window, rows, preferences().reduced),
        "scales": [],
    }
    run = task.start_bar.run_button
    field = task.option_panel.option_form_widget.option_items["mode"].control_widget
    for screen in [*app.screens(), app.primaryScreen()]:
        window.move(screen.availableGeometry().topLeft() + QPoint(30, 30))
        await asyncio.sleep(0.4)
        assert window.screen() == screen
        result["scales"].append(window.devicePixelRatioF())
        for widget in (run, field):
            point = widget.mapTo(window, widget.rect().center())
            hit = window.childAt(point)
            assert hit is widget or (hit and widget.isAncestorOf(hit))

    initial_size = window.size()
    window.showMaximized()
    await asyncio.sleep(0.4)
    assert window.isMaximized() and window.windowOpacity() == 0
    result["maximized"] = window.size().toTuple()
    window.showNormal()
    await asyncio.sleep(0.4)
    assert not window.isMaximized() and window.size() == initial_size
    result["restored"] = window.size().toTuple()

    if not preferences().high_contrast:
        result["contrast"] = await _check_contrast(window, rows)
    for theme in (Theme.DARK, Theme.LIGHT, Theme.AUTO):
        setTheme(theme, save=False)
        await asyncio.sleep(0.25)
        assert (
            task.option_panel.option_form_widget.option_items["mode"].control_widget
            is field
        )
    window.appearance.set_mica(True)
    result["mica_enabled"] = window.isMicaEffectEnabled()
    window.appearance.set_mica(False)
    assert not window.isMicaEffectEnabled()
    assert not window.isActiveWindow() and window.windowOpacity() == 0
    return result
