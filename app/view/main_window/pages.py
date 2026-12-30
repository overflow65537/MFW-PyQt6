"""Create each page once and wire commands through explicit public entry points."""

from PySide6.QtCore import QObject
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import NavigationItemPosition

from app.common.config import cfg
from app.view.bundle_interface import BundleInterface
from app.view.dashboard_interface import DashboardInterface
from app.view.monitor_interface import MonitorInterface
from app.view.schedule_interface.schedule_interface import ScheduleInterface
from app.view.setting_interface.setting_interface import SettingInterface
from app.view.task_interface.task_interface_logic import TaskInterface


class DesktopPages(QObject):
    def __init__(self, window, services, *, developer, hotkeys):
        super().__init__(window)
        self.services = services
        routes = self.routes = window.routes
        self.home = DashboardInterface(
            services,
            open_task=lambda: routes.open("task", user_navigation=True),
            start_task=self.start,
            open_monitor=routes.open_monitor,
            open_schedule=lambda: routes.open("schedule"),
            open_setting=lambda: routes.open("setting"),
        )
        routes.add("home", self.home, FIF.HOME, self.tr("Home"))
        self.monitor = MonitorInterface(services)
        self.monitor.feed.open_requested.connect(routes.open_monitor)
        self.tasks = TaskInterface(services, preview_feed=self.monitor.feed)
        routes.add("task", self.tasks, FIF.CHECKBOX, self.tr("Task"))
        routes.add("monitor", self.monitor, FIF.PROJECTOR, self.tr("Monitor"))
        self.schedule = ScheduleInterface(services)
        routes.add("schedule", self.schedule, FIF.CALENDAR, self.tr("Schedule"))
        if developer:
            from app.view.test_interface.test_interface import TestInterface

            self.test = TestInterface(
                services, controls=self.tasks.run_controls, replay=window.tutorial.replay
            )
            routes.add("test", self.test, FIF.MEGAPHONE, self.tr("Developer tools"))
        self.bundles = None
        self.settings = SettingInterface(services, hotkeys=hotkeys)
        if cfg.get(cfg.multi_resource_adaptation):
            self.enable_bundles()
        else:
            routes.add_announcement(self.tr("Announcement"), window.announcements.show)
        routes.add(
            "setting",
            self.settings,
            FIF.SETTING,
            self.tr("Setting"),
            position=NavigationItemPosition.BOTTOM,
        )
        routes.open_initial()

    def enable_bundles(self):
        if self.bundles is None:
            self.bundles = BundleInterface(self.services)
        self.routes.show_bundles(self.bundles, self.tr("Bundle"))

    def start(self, target):
        controls = self.tasks.run_controls
        command = controls.start(target)
        if command is None:
            return

        def accepted(done):
            if done.cancelled() or done.exception():
                return
            if (
                done.result().accepted
                and self.services.tasks.target == target
                and self.services.runtime.snapshot().unavailable != "closing"
            ):
                self.routes.on_task_start()

        command.add_done_callback(accepted)
