"""Window routes. Only a deliberate visit can advance the first-run tutorial."""

from PySide6.QtCore import QObject, Signal
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import NavigationItemPosition

from app.common.config import cfg
from app.utils.logger import logger
from app.widget.page_arrival import PageArrival


class WindowNavigation(QObject):
    visited = Signal()
    _startup_pages = ("home", "task", "monitor", "schedule", "setting")

    def __init__(self, window, select):
        super().__init__(window)
        self.window = window
        self._select = select
        self._pages = {}
        self._arrival = None
        stack = window.stackedWidget
        if hasattr(stack, "setAnimationEnabled"):
            stack.setAnimationEnabled(False)

    def add(self, key, page, icon, text, **kwargs):
        if key in self._pages:
            return
        self.window.addSubInterface(page, icon, text, **kwargs)
        self._pages[key] = page

    def show_bundles(self, page, text):
        """Replace the announcement entry, including when enabled after startup."""
        bar = self.window.navigationInterface
        bar.removeWidget("announcement_button")
        if page is None or "bundle" in self._pages:
            return
        if "setting" not in self._pages:
            self.add(
                "bundle", page, FIF.FOLDER, text, position=NavigationItemPosition.BOTTOM
            )
            return
        if self.window.stackedWidget.indexOf(page) < 0:
            self.window.stackedWidget.addWidget(page)
        bar.insertItem(
            0,
            page.objectName(),
            FIF.FOLDER,
            text,
            onClick=lambda: self.open(page, user_navigation=True),
            selectable=True,
            position=NavigationItemPosition.BOTTOM,
        )
        self._pages["bundle"] = page

    def add_announcement(self, text, show):
        self.window.navigationInterface.insertItem(
            0,
            "announcement_button",
            FIF.MEGAPHONE,
            text,
            onClick=show,
            selectable=False,
            position=NavigationItemPosition.BOTTOM,
        )

    def open_initial(self):
        key = cfg.get(cfg.startup_page)
        if key == "last":
            key = cfg.get(cfg.last_active_page)
        self.open(key if key in self._startup_pages and key in self._pages else "home")
        if self._arrival is None and hasattr(
            self.window.stackedWidget, "setAnimationEnabled"
        ):
            self._arrival = PageArrival(self.window.stackedWidget)

    def remember(self):
        current = self.window.stackedWidget.currentWidget()
        for key in self._startup_pages:
            if current is not None and current is self._pages.get(key):
                cfg.set(cfg.last_active_page, key)
                return

    def open(self, target, *, user_navigation=False):
        page = self._pages.get(target) if isinstance(target, str) else target
        stack = self.window.stackedWidget
        if page is None or stack.indexOf(page) < 0:
            return
        try:
            self._select(page)
        except (AttributeError, TypeError) as exc:
            logger.warning("Could not switch through FluentWindow: %s", exc)
            try:
                stack.setCurrentWidget(page, popOut=False)
            except TypeError:
                stack.setCurrentWidget(page)
        if user_navigation:
            self.visited.emit()

    def is_current(self, key):
        return (
            key in self._pages
            and self.window.stackedWidget.currentWidget() is self._pages[key]
        )

    def tutorial_anchor(self, page, key):
        widget = self._pages.get(page)
        if widget is not None:
            return widget.tutorial_anchor(key)
        return None

    def on_task_start(self):
        if self.window.stackedWidget.currentWidget() is self._pages.get("home"):
            self.open("task")

    def open_monitor(self):
        self.open("monitor")
