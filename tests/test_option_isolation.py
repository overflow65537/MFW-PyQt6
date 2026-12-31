"""A rejected edit cannot leak into a later write or into published snapshots."""

from copy import deepcopy
from unittest.mock import patch

import pytest

from app.common.constants import _CONTROLLER_, _PRETASK_, _RESOURCE_, POST_ACTION


def test_committed_edit_does_not_depend_on_a_second_unlocked_read(editor):
    services, disk, _ = editor
    config = services.configs.get_current_config()
    config.name = "edited"
    with patch.object(services._config_repo, "get", side_effect=OSError("later read")):
        assert services._config_service.update_config("A", config)
    assert disk.get("A").name == config._original["name"] == "edited"


@pytest.mark.parametrize("error", [False, OSError("disk unavailable")])
@pytest.mark.parametrize(
    "task_id,command,args",
    [
        ("T", "update_options", ({"example": {"value": "failed"}},)),
        ("T", "update_speedrun_config", ({"enabled": True},)),
        (_CONTROLLER_, "update_controller_options", ({"gpu": 3},)),
        (
            _CONTROLLER_,
            "update_controller_field",
            ("Offline", "adb", "adb_wait_time", 5),
        ),
        (_CONTROLLER_, "update_controller_device", ("Offline", "D", {"address": "0"})),
        (
            _CONTROLLER_,
            "update_controller_selection",
            ("Offline", {"display_short_side": 5}),
        ),
        (_RESOURCE_, "update_resource_selection", ("Next",)),
        (_RESOURCE_, "update_resource_options", ({"level": {"value": 0}}, ["level"])),
        (_RESOURCE_, "update_setting_options", ({"example": {"value": False}},)),
        (_PRETASK_, "update_options", ({"entry_0_option": {"value": "failed"}},)),
        (POST_ACTION, "update_post_action", ({"none": False, "shutdown": True},)),
    ],
)
def test_failure_does_not_publish_or_pollute_the_next_write(
    editor, task_id, command, args, error
):
    c, repo, _ = editor
    service = c._option_service
    service.task_service.interface["resource"][0]["option"] = ["level"]
    if task_id == _PRETASK_:
        service.task_service.interface["pretask"] = [{"exec": "unused", "option": ["option"]}]
        service.task_service.interface["option"]["option"] = {"cases": [{"name": "failed"}]}
    assert service.select_task(task_id)
    saved = deepcopy(service.get_options())
    before = repo.load_config("A")
    tasks = [t.to_dict() for t in c.tasks.get_tasks()]
    events = []
    for event in (
        c._core_signals.option_updated,
        c._core_signals.task_updated,
    ):
        event.connect(events.append)
    with patch.object(
        c._config_repo, "save_config", return_value=False, side_effect=error or None
    ) as save:
        assert not getattr(service, command)(*args)
        save.assert_called_once()
    assert not events
    assert repo.load_config("A") == before
    assert [t.to_dict() for t in c.tasks.get_tasks()] == tasks
    assert service.get_options() == saved
    assert service.update_controller_options({"agent_timeout": 42})
    for entry in before["tasks"]:
        if entry["item_id"] == _CONTROLLER_:
            entry["task_option"]["agent_timeout"] = 42
    assert repo.load_config("A") == before


def test_select_missing_task_keeps_previous_binding(editor):
    c, _, _ = editor
    before = c.options.get_options()
    assert not c.options.select_task(c.tasks.target, "gone")
    assert c.options.current_task_id == "T"
    assert c.options.get_options() == before
