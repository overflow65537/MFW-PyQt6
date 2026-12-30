"""Optional layout and paint probes for the disposable desktop sample."""

import asyncio
import json
from operator import attrgetter
from pathlib import Path
from time import perf_counter

from PySide6.QtCore import QAbstractAnimation, QEvent, QObject, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QSplitter

_ANCHORS = {
    "home": "title_label subtitle_label version_label _hero_card release actions.start_button",
    "tasks": (
        "main_splitter config_selection.task_list config_selection.add_button "
        "config_selection.delete_button task_info.task_list task_info.add_button "
        "task_info.select_all_button task_info.deselect_all_button start_bar.run_button "
        "option_panel.option_area_widget option_panel.segmented_switcher option_panel.splitter "
        "log_output_widget.monitor_card log_output_widget.log_scroll_area "
        "log_output_widget.generate_log_zip_button"
    ),
    "settings": "scroll_area header groups startup tasks appearance compatibility",
    "schedule": "form.config_selector form.add_button form.enabled_checkbox listing.schedule_table",
    "monitor": "preview_label preview_card control_card monitor_control_button save_button",
    "bundles": "list_widget add_bundle_button update_all_button license_button detail_card scroll_area",
    "test": "header switch_button run_button restart_button replay_button log_view",
}


def geometry(window, page, dialog=None):
    widgets = {"navigation": window.navigationInterface, "page": page}
    for key, paths in _ANCHORS.items():
        if getattr(window.pages, key, None) is page:
            widgets.update((p, attrgetter(p)(page)) for p in paths.split())
            break
    if page is window.pages.tasks:
        rows = page.task_info.task_list
        row = rows._task_widgets["T0"]
        widgets.update(
            check=row.checkbox,
            name=row.name_label,
            summary=row.option_label,
            delete=row.setting_button,
            left=page.main_splitter.handle(1),
            right=page.main_splitter.handle(2),
        )
        fields = page.option_panel.option_form_widget.option_items
        widgets["mode"] = fields["mode"].control_widget
    if dialog:
        widgets.update(
            dialog=dialog.widget,
            edit=dialog.name_edit,
            confirm=dialog.yesButton,
            cancel=dialog.cancelButton,
        )

    result = {}
    for name, widget in widgets.items():
        pos = widget.mapTo(window, QPoint())
        center = widget.mapTo(window, widget.rect().center())
        hit = window.childAt(center)
        item = {
            "rect": [pos.x(), pos.y(), widget.width(), widget.height()],
            "visible": widget.isVisible(),
            "enabled": widget.isEnabled(),
            "hit": hit is widget or (hit is not None and widget.isAncestorOf(hit)),
        }
        if isinstance(widget, QSplitter):
            item["sizes"] = widget.sizes()
        if isinstance(widget, QAbstractScrollArea):
            item["range"] = [
                widget.horizontalScrollBar().maximum(),
                widget.verticalScrollBar().maximum(),
            ]
        result[name] = item
    anchors = {w: k for k, w in widgets.items()}
    result["focus"] = anchors.get(QApplication.focusWidget())
    chain = []
    widget = page.nextInFocusChain()
    while widget is not page:
        if widget in anchors and widget.focusPolicy() & Qt.FocusPolicy.TabFocus:
            chain.append(anchors[widget])
        widget = widget.nextInFocusChain()
    result["tab"] = chain
    return result


async def capture_variants(window, output, snapshot):
    from qfluentwidgets import Theme

    from app.view.task_interface.components.list_item import RenameConfigDialog

    for theme in (Theme.LIGHT, Theme.DARK):
        for key in _ANCHORS:
            page = getattr(window.pages, key, None)
            if page is not None:
                await snapshot(page, theme, 1170 if theme == Theme.DARK else 1280)
    task = window.pages.tasks
    await snapshot(task, Theme.LIGHT, 1536)
    splitter = task.main_splitter
    handle = splitter.handle(1)
    middle = handle.rect().center()
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=middle)
    QTest.mouseMove(handle, middle - QPoint(75, 0))
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=middle)
    await asyncio.sleep(0.4)
    save_layout(window, task, output, "Dragged")
    splitter.reset_saved_layout()
    await asyncio.sleep(0.1)
    save_layout(window, task, output, "Reset")
    dialog = RenameConfigDialog("A", window)
    dialog.open()
    await asyncio.sleep(0.4)
    save_layout(window, task, output, "Dialog", dialog)
    dialog.reject()
    await asyncio.sleep(0.3)
    dialog.deleteLater()


def save_layout(window, page, output, name, dialog=None):
    data = geometry(window, page, dialog)
    (output / f"{name}.json").write_text(json.dumps(data, indent=2), encoding="utf8")
    assert window.grab().save(str(output / f"{name}.png"))


class PaintSample(QObject):
    """Observe Qt paint delivery, not display presentation or compositor FPS."""

    def __init__(self, target):
        super().__init__()
        self.paints = []
        self.target = target
        target.installEventFilter(self)
        self.start = perf_counter()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Paint:
            self.paints.append(self.elapsed())
        return False

    def elapsed(self):
        return round((perf_counter() - self.start) * 1000, 2)

    def finish(self):
        self.target.removeEventFilter(self)
        return self.paints[0] if self.paints else None


async def measure_interaction(window, rows, select):
    """Run separately after the legacy measurements, starting on B."""
    page = window.pages.tasks
    async with asyncio.timeout(15):
        probe = PaintSample(rows.viewport())
        assert select("A")
        result = {"switch_request": probe.elapsed()}
        await asyncio.sleep(0)
        while True:
            visible = [
                rows.item(i)
                for i in range(rows.count())
                if rows.viewport().rect().intersects(rows.visualItemRect(rows.item(i)))
            ]
            if (
                visible
                and all(
                    getattr(rows.itemWidget(item), "task", None) for item in visible
                )
                and rows.rows.current
            ):
                break
            await asyncio.sleep(0.003)
        result["first_rows"] = probe.elapsed()
        while rows._loading_tasks or getattr(rows, "_pending_refresh", False):
            await asyncio.sleep(0.003)
        result["all_rows"] = probe.elapsed()
        result["switch_paint"] = probe.finish()

        panel = page.option_panel
        probe = PaintSample(panel.option_area_widget.viewport())
        assert rows.select_item("T0")
        result["form_request"] = probe.elapsed()
        fields = panel.option_form_widget.option_items
        while not (
            fields.get("mode")
            and fields["mode"].control_widget.isVisible()
            and fields["mode"].control_widget.isEnabled()
        ):
            await asyncio.sleep(0.003)
        result["form_input"] = probe.elapsed()
        await asyncio.sleep(0.01)
        # The baseline keeps its fade group on a separate QObject.
        owners = [panel]
        if animator := getattr(panel, "_option_animator", None):
            owners.append(animator)
        while any(
            a.state() == QAbstractAnimation.State.Running and a.loopCount() != -1
            for owner in owners
            for a in owner.findChildren(QAbstractAnimation)
        ):
            await asyncio.sleep(0.005)
        result["form_settled"] = probe.elapsed()
        result["form_paint"] = probe.finish()
        return result


def compare_layouts(before: Path, after: Path):
    """Compare only named layout snapshots, even for a whole language matrix."""
    files = [
        p.relative_to(before)
        for p in before.rglob("*.json")
        if p.with_suffix(".png").is_file()
    ]
    if not files:
        raise ValueError(f"No layout snapshots in {before}")
    failures = []
    for path in sorted(files):
        if not (after / path).is_file():
            failures.append(f"Missing {path}")
            continue
        a, b = (
            json.loads((root / path).read_text(encoding="utf8"))
            for root in (before, after)
        )
        for key in sorted(a.keys() | b.keys()):
            if a.get(key) != b.get(key):
                failures.append(f"{path} {key}: {a.get(key)} -> {b.get(key)}")
    if failures:
        raise AssertionError("\n".join(failures))
    return len(files)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Compare --visual layout captures.")
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    print(f"Matched {compare_layouts(args.before, args.after)} layout snapshots")
