"""Minimal persisted controller store shared by platform-specific widget tests."""

from copy import deepcopy
from types import SimpleNamespace

from app.common.constants import _CONTROLLER_
from app.desktop.contracts import EditorTarget
from app.desktop.facade.option_facade import OptionFacade
from app.desktop.option_service import OptionService
from app.desktop.signals import EditorSignals
from app.desktop.task_service import TaskService


class ControllerStore:
    ensure_speedrun_config_for_task = TaskService.ensure_speedrun_config_for_task

    def __init__(self, task, interface):
        self.task = task
        self.interface = interface
        target = EditorTarget("test", 1)
        self.config_service = SimpleNamespace(
            target=target, accepts=lambda candidate, **kwargs: candidate == target
        )
        self.updates = 0

    def get_task(self, task_id):
        return self.task if task_id == _CONTROLLER_ else None

    def update_task(self, task):
        self.updates += 1
        self.task.task_option = deepcopy(task.task_option)
        return True

    def refresh_hidden_flags(self):
        pass


def controller_coordinator(task, interface):
    store = ControllerStore(task, interface)
    options = OptionFacade(OptionService(store, EditorSignals()))
    assert options.select_task(store.config_service.target, _CONTROLLER_)
    return SimpleNamespace(
        interface_api=SimpleNamespace(data=interface), options=options, store=store
    )
