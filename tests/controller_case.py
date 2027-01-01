"""Minimal persisted controller store shared by platform-specific widget tests."""

import gc
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from app.common.constants import _CONTROLLER_
from app.desktop.config_service import ConfigService
from app.desktop.contracts import EditorTarget
from app.desktop.facade.option_facade import OptionFacade
from app.desktop.option_service import OptionService
from app.desktop.signals import EditorSignals
from app.desktop.task_service import TaskService
from app.view.task_interface.components.option_widget_mixin.controller_setting_mixin import (
    ControllerSettingWidget,
)


class ControllerStore(TaskService):
    def __init__(self, task, interface):
        self.task = task
        self.interface = interface
        target = EditorTarget("test", 1)
        self.config_service = Mock(
            spec=ConfigService,
            target=target,
            accepts=lambda candidate, **kwargs: candidate == target,
        )
        self.updates = 0

    def get_task(self, task_id):
        return self.task if task_id == _CONTROLLER_ else None

    def update_task(self, task_data):
        self.updates += 1
        self.task.task_option = deepcopy(task_data.task_option)
        return True

    def refresh_hidden_flags(self, tasks=None, interface=None):
        pass


class ControllerWidgetCase(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.app = QApplication.instance() or QApplication([])
        # Collect cycles involving Qt callbacks on the GUI thread, before
        # a device worker can trigger Python garbage collection.
        cls.addClassCleanup(gc.collect)

    def controller_widget(self, task, interface) -> ControllerSettingWidget:
        store = ControllerStore(task, interface)
        options = OptionFacade(OptionService(store, EditorSignals()))
        assert options.select_task(store.config_service.target, _CONTROLLER_)
        coordinator = SimpleNamespace(
            interface_api=SimpleNamespace(data=interface), options=options, store=store
        )
        widget = ControllerSettingWidget(coordinator)

        def dispose():
            # Release the parentless panel on the GUI thread before worker tests run.
            widget.deleteLater()
            QApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)

        self.addCleanup(dispose)
        widget.create_settings()
        self.app.processEvents()
        return widget
