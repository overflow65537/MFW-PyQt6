from copy import deepcopy

import pytest

from app.common.constants import _RESOURCE_
from app.core.item import CoreSignalBus
from app.core.service.config_service import ConfigService, JsonConfigRepository
from app.core.service.option_service import OptionService
from app.core.service.task_service import TaskService


@pytest.fixture
def services(tmp_path):
    interface = {
        "name": "Test",
        "controller": [{"name": "Android", "type": "Adb"}],
        "resource": [{"name": "A", "option": ["level"]}, {"name": "B"}],
        "setting": [{"name": "General", "option": ["common", "regional"]}],
        "task": [{"name": "Daily", "option": ["level"], "entry": "Start"}],
        "option": {
            "common": {"cases": [{"name": "yes"}]},
            "regional": {"resource": ["B"], "cases": [{"name": "on"}]},
            "level": {"cases": [{"name": "1"}, {"name": "2"}]},
        },
    }
    bus = CoreSignalBus()
    repo = JsonConfigRepository(tmp_path / "main.json", tmp_path / "configs", interface)
    configs = ConfigService(repo, bus)
    tasks = TaskService(configs, bus, interface)
    return configs, tasks, OptionService(tasks, bus)


def test_setting_survives_resource_edits_and_filtered_forms(services):
    configs, tasks, options = services
    options.select_task(_RESOURCE_)
    stale = deepcopy(tasks.get_task(_RESOURCE_))
    assert options.update_resource_selection("B")
    assert options.update_setting_options({"regional": {"value": "on"}})
    assert options.update_resource_selection("A")
    assert "regional" not in options.get_setting_form_structure()
    assert options.update_setting_options({"common": {"value": "yes"}})
    expected = {"regional": {"value": "on"}, "common": {"value": "yes"}}
    assert options.get_options()["setting_options"] == expected
    assert options.update_resource_options({"level": {"value": "2"}}, ["level"])
    assert configs.get_current_setting_options() == expected
    assert tasks.update_tasks([stale])
    assert configs.get_current_setting_options() == expected
