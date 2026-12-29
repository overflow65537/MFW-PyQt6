from __future__ import annotations

import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.common.constants import _RESOURCE_
from app.core.item import ConfigItem, CoreSignalBus, TaskItem
from app.core.service.config_service import ConfigService, JsonConfigRepository
from app.core.service.task_service import TaskService
from app.core.utils.pipeline_helper import get_pipeline_override_from_task_option
from app.core.utils.task_options import sync_task_options


def _interface():
    return {
        "name": "Test",
        "controller": [{"name": "Android", "type": "Adb"}],
        "resource": [{"name": "Default", "path": ["resource"]}],
        "task": [{"name": "Daily", "entry": "Start", "option": ["collect"]}],
        "option": {
            "collect": {
                "type": "switch",
                "label": "领取奖励",
                "default_case": "Yes",
                "cases": [
                    {"name": "No"},
                    {"name": "Yes", "pipeline_override": {"Claim": {"enabled": True}}},
                ],
            }
        },
    }


class TaskOptionSyncTests(unittest.TestCase):
    def test_merge_respects_branch_selection_and_flat_input_fields(self):
        interface = _interface()
        interface["task"][0]["option"] = ["mode", "keys"]
        interface["option"].update(
            {
                "mode": {
                    "default_case": "auto",
                    "cases": [
                        {"name": "auto", "option": "collect"},
                        {"name": "manual", "option": ["count", "flags"]},
                    ],
                },
                "flags": {
                    "type": "checkbox",
                    "default_case": ["a"],
                    "cases": [
                        {"name": "a", "option": "collect"},
                        {"name": "b", "option": "count"},
                    ],
                },
                "count": {
                    "type": "input",
                    "inputs": [
                        {"name": "num", "default": "3", "pipeline_type": "int"},
                        {"name": "note", "default": "new"},
                        {"name": "password", "password": True, "default": "ignored"},
                    ],
                },
                "keys": {
                    "type": "hotkey",
                    "hotkeys": [
                        {"name": "one", "default": "A"},
                        {"name": "two", "default": "B"},
                    ],
                },
            }
        )
        task = TaskItem(
            "Daily",
            "t1",
            True,
            {
                "mode": {
                    "value": "manual",
                    "branches": {
                        "manual": {
                            "count": {"num": 0, "note": ""},
                            "flags": {"value": ["b"]},
                        }
                    },
                },
                "keys": {"value": {"one": ""}},
                "old": False,
                "_speedrun_config": {"enabled": False},
            },
        )
        self.assertTrue(sync_task_options([task], interface))
        branches = task.task_option["mode"]["branches"]
        self.assertTrue(branches["auto"]["collect"]["hidden"])
        manual = branches["manual"]
        self.assertEqual({"num": 0, "note": "", "password": ""}, manual["count"])
        self.assertEqual(["b"], manual["flags"]["value"])
        nested = manual["flags"]["branches"]
        self.assertTrue(nested["a"]["collect"]["hidden"])
        self.assertNotIn("hidden", nested["b"]["count"])
        self.assertEqual(3, nested["b"]["count"]["value"]["num"])
        self.assertEqual({"one": "", "two": "B"}, task.task_option["keys"]["value"])
        self.assertFalse(task.task_option["old"])
        self.assertEqual({"enabled": False}, task.task_option["_speedrun_config"])
        self.assertFalse(sync_task_options([task], interface))
        self.assertNotIn(
            "Claim",
            get_pipeline_override_from_task_option(
                interface, task.task_option, task.item_id
            ),
        )

    def test_preserve_falsy_values_and_ignore_label_default_case_changes(self):
        interface = _interface()
        tasks = [
            TaskItem("Daily", str(i), True, {"collect": {"value": value}})
            for i, value in enumerate([False, 0, "", [], "No"])
        ]
        tasks.extend(
            [
                TaskItem("Daily", _RESOURCE_, True, {}),
                TaskItem("Unknown", "u", True, {}),
            ]
        )
        saved = deepcopy(tasks)
        interface["option"]["collect"]["label"] = "changed"
        interface["option"]["collect"]["cases"].append({"name": "Extra"})
        self.assertFalse(sync_task_options(tasks, interface))
        self.assertEqual(saved, tasks)

    def test_legacy_scalar_parent_and_deleted_option(self):
        interface = _interface()
        interface["option"]["collect"]["cases"][0]["option"] = "new"
        interface["option"]["new"] = {"cases": [{"name": "x"}]}
        task = TaskItem("Daily", "1", True, {"collect": "No"})
        self.assertTrue(sync_task_options([task], interface))
        self.assertEqual("No", task.task_option["collect"]["value"])
        previous = deepcopy(task.task_option)
        sync_task_options([task], _interface())
        self.assertEqual(previous, task.task_option)

    def test_switch_alias_merges_into_saved_branch_once(self):
        interface = _interface()
        interface["option"]["collect"]["cases"][1].update(
            name="yes", option=["input", "extra"]
        )
        interface["option"]["input"] = {
            "type": "input",
            "inputs": [{"name": "count", "default": 1}],
        }
        interface["option"]["extra"] = {"cases": [{"name": "A"}]}
        task = TaskItem(
            "Daily",
            "t1",
            True,
            {"collect": {"value": "Yes", "branches": {"Yes": {"input": {"count": 0}}}}},
        )
        self.assertTrue(sync_task_options([task], interface))
        branches = task.task_option["collect"]["branches"]
        self.assertEqual(
            {"Yes": {"input": {"count": 0}, "extra": {"value": "A"}}}, branches
        )
        self.assertFalse(sync_task_options([task], interface))

    def test_builtin_defaults_follow_the_same_rules(self):
        interface = _interface()
        interface["task"][0].update(builtin=True, builtin_key="daily")
        task = TaskItem(
            "Daily", "t1", True, {}, task_source="builtin", builtin_key="daily"
        )
        other = TaskItem("Daily", "t2", True, {})
        self.assertTrue(sync_task_options([task, other], interface))
        self.assertEqual({"collect": {"value": "Yes"}}, task.task_option)
        self.assertEqual({}, other.task_option)


class TaskOptionUpgradeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        path = Path(root.name)
        self.bus = CoreSignalBus()
        self.interface = _interface()
        repo = JsonConfigRepository(
            path / "main.json", path / "configs", self.interface
        )
        self.configs = ConfigService(repo, self.bus)
        self.config_id = self.configs.current_config_id
        config = self.configs.get_current_config()
        config.tasks[3:3] = [
            TaskItem("Daily", task_id, True, {}) for task_id in ("t1", "t2")
        ]
        config.interface_task_list_materialized = True
        self.configs.update_config(self.config_id, config)

    def test_startup_persists_once_and_keeps_instances_independent(self):
        with patch.object(
            self.configs, "update_config", wraps=self.configs.update_config
        ) as save:
            service = TaskService(self.configs, self.bus, self.interface)
            save.assert_called_once()
            saved = self.configs.repo.load_config(self.config_id)["tasks"][3]
            self.assertEqual({"collect": {"value": "Yes"}}, saved["task_option"])
            service.on_config_changed(self.config_id)
            service.reload_interface(self.interface)
            save.assert_called_once()
        service.add_task("Daily")
        added = service.get_tasks()[-2]
        self.assertEqual({"value": "Yes"}, added.task_option["collect"])
        added.task_option["collect"]["value"] = "No"
        self.assertEqual("Yes", service.get_task("t2").task_option["collect"]["value"])

    def test_hot_reload_and_bundle_switch_target_only_the_new_config(self):
        old = _interface()
        old["task"][0].pop("option")
        service = TaskService(self.configs, self.bus, old)
        service.reload_interface(self.interface)
        other = ConfigItem(
            "Other",
            "other",
            [TaskItem("Daily", "t3", True, {})],
            [],
            "B",
            interface_task_list_materialized=True,
        )
        self.configs.save_config("other", other)
        self.configs.current_config_id = "other"
        interface = _interface()
        interface["task"][0]["option"] = ["different"]
        interface["option"]["different"] = {"cases": [{"name": "v"}]}
        service.reload_interface(interface)
        self.assertEqual(
            {"different": {"value": "v"}}, service.get_task("t3").task_option
        )
        original = self.configs.get_config(self.config_id).tasks[3]
        self.assertEqual({"collect": {"value": "Yes"}}, original.task_option)
