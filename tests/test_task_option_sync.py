from __future__ import annotations

import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.common.constants import _RESOURCE_
from app.desktop.facade.option_facade import OptionFacade
from app.desktop.facade.task_facade import TaskFacade
from app.core.item import ConfigItem, TaskItem
from app.desktop.signals import EditorSignals, ViewSignalBus, RuntimeSignals
from app.core.config.repository import JsonConfigRepository
from app.desktop.coordinator import ServiceCoordinator, open_editor_services
from app.desktop.option_service import OptionService
from app.desktop.task_service import TaskService
from app.core.utils.pipeline_helper import get_pipeline_override_from_task_option
from app.core.utils.task_options import sync_task_options
from app.view.task_interface.components.list_widget import TaskDragListWidget
from app.view.task_interface.components.option_framework.option_form_widget import (
    OptionFormWidget,
)
from app.view.task_interface.components.option_widget import OptionWidget


def _task(service: TaskService, key: str) -> TaskItem:
    task = service.get_task(key)
    assert task is not None, key
    return task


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
        self.assertEqual("3", nested["b"]["count"]["value"]["num"])
        self.assertEqual({"one": "", "two": "B"}, task.task_option["keys"]["value"])
        self.assertFalse(task.task_option["old"])
        self.assertEqual({"enabled": False}, task.task_option["_speedrun_config"])
        self.assertCountEqual(["collect", "count", "keys"], task.unread_options)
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
        self.assertEqual(["new"], task.unread_options)
        self.assertEqual("No", task.task_option["collect"]["value"])
        previous = deepcopy(task.task_option)
        self.assertTrue(sync_task_options([task], _interface()))
        self.assertEqual([], task.unread_options)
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
        self.assertEqual(["extra"], task.unread_options)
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
        self.assertEqual(["collect"], task.unread_options)
        self.assertEqual({}, other.task_option)


class TaskOptionUpgradeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        path = Path(root.name)
        self.bus = EditorSignals()
        self.interface = _interface()
        repo = JsonConfigRepository(
            path / "main.json", path / "configs", self.interface
        )
        self.configs, _ = open_editor_services(repo, self.bus)
        self.config_id = self.configs.current_config_id
        config = self.configs.get_current_config()
        config.tasks[3:3] = [
            TaskItem("Daily", task_id, True, {}) for task_id in ("t1", "t2")
        ]
        config.interface_task_list_materialized = True
        self.configs.update_config(self.config_id, config)

    def test_form_restores_hidden_siblings_by_branch_and_ignores_removed_cases(self):
        child = {
            "name": "level",
            "type": "combobox",
            "options": ["X", "Y"],
        }
        structure = {
            "mode": {
                "type": "combobox",
                "options": ["A", "B"],
                "children": {"A": child, "B": child},
            }
        }
        saved = {
            "mode": {
                "value": "A",
                "branches": {
                    "A": {"level": {"value": "X"}},
                    "B": {"level": {"value": "Y", "hidden": True}},
                    "removed": {"level": {"value": "Y"}},
                },
            }
        }
        form = OptionFormWidget()
        self.addCleanup(form.deleteLater)
        form.build_from_structure(structure, saved)
        mode = form.option_items["mode"]
        (a,) = mode.get_child_widgets_for_value("A")
        (b,) = mode.get_child_widgets_for_value("B")
        self.assertFalse(mode.get_child_widgets_for_value("removed"))
        self.assertEqual(a.control_widget.currentText(), "X")
        self.assertEqual(b.control_widget.currentText(), "Y")
        self.assertFalse(a.isHidden())
        self.assertTrue(b.isHidden())
        edits = []
        form.bind_fields(lambda field, value: edits.append((field.path, value)) or True)
        mode.control_widget.setCurrentIndex(1)
        self.assertTrue(a.isHidden())
        self.assertFalse(b.isHidden())
        self.assertEqual(b.control_widget.currentText(), "Y")
        b.control_widget.setCurrentIndex(0)
        self.assertEqual(edits, [(("mode",), "B"), (("mode", "B", "level"), "X")])

    def test_startup_persists_once_and_read_state_is_per_instance(self):
        with patch.object(
            self.configs, "update_config", wraps=self.configs.update_config
        ) as save:
            service = TaskService(self.configs, self.bus, self.interface)
            save.assert_called_once()
            saved = self.configs.repo.load_config(self.config_id)["tasks"][3]
            self.assertEqual({"collect": {"value": "Yes"}}, saved["task_option"])
            self.assertEqual(["collect"], saved["unread_options"])
            service.on_config_changed(self.config_id)
            service.reload_interface(self.interface)
            save.assert_called_once()
        self.assertTrue(service.set_checked(self.configs.target, ["t1"], False))
        self.assertEqual(["collect"], _task(service, "t1").unread_options)
        self.assertTrue(service.mark_options_read("t1", ["collect"]))
        self.assertFalse(service.mark_options_read("t1", ["collect"]))
        self.assertNotIn(
            "unread_options", self.configs.repo.load_config(self.config_id)["tasks"][3]
        )
        service = TaskService(self.configs, self.bus, self.interface)
        self.assertEqual([], _task(service, "t1").unread_options)
        self.assertEqual(["collect"], _task(service, "t2").unread_options)
        service.add_task("Daily")
        added = service.get_tasks()[-2]
        self.assertEqual([], added.unread_options)
        self.assertEqual({"value": "Yes"}, added.task_option["collect"])
        added.task_option["collect"]["value"] = "No"
        self.assertEqual("Yes", _task(service, "t2").task_option["collect"]["value"])

    def test_filtered_options_wait_for_the_matching_resource(self):
        self.interface["task"][0]["option"].append("hidden")
        self.interface["option"]["hidden"] = {
            "resource": ["Other"],
            "cases": [{"name": "on", "option": "child"}],
        }
        self.interface["option"]["child"] = {"cases": [{"name": "x"}]}
        service = TaskService(self.configs, self.bus, self.interface)
        options = OptionService(service, self.bus)
        self.assertEqual(["collect"], options.get_visible_unread_options("t1"))
        service.mark_options_read("t1", ["collect"])
        self.assertEqual([], options.get_visible_unread_options("t1"))
        self.assertEqual(
            ["hidden"], self.configs.get_current_config().tasks[3].unread_options
        )
        _task(service, _RESOURCE_).task_option["resource"] = "Other"
        self.assertEqual(["hidden"], options.get_visible_unread_options("t1"))

    def test_unread_child_is_acknowledged_only_in_the_branch_that_added_it(self):
        service = TaskService(self.configs, self.bus, self.interface)
        options = OptionService(service, self.bus)
        service.mark_options_read("t1", ["collect"])
        self.interface["option"]["extra"] = {"cases": [{"name": "x"}]}
        for case in self.interface["option"]["collect"]["cases"]:
            case["option"] = ["extra"]
        service.reload_interface(self.interface)
        options.select_task("t1")
        self.assertEqual(["extra"], options.get_visible_unread_options("t1"))
        self.assertTrue(service.mark_options_read("t1", ["extra"]))
        self.assertEqual([], options.get_visible_unread_options("t1"))
        service.on_config_changed(self.config_id)
        task = _task(service, "t1")
        assert task is not None
        self.assertEqual([["collect", "No", "extra"]], task.unread_option_paths)
        self.assertFalse(service.mark_options_read("t1", ["extra"]))
        task.task_option["collect"]["value"] = "No"
        self.assertEqual(["extra"], options.get_visible_unread_options("t1"))
        self.assertTrue(service.mark_options_read("t1", ["extra"]))
        self.assertEqual([], self.configs.get_current_config().tasks[3].unread_options)

    def test_hot_reload_and_bundle_switch_target_only_the_new_config(self):
        old = _interface()
        old["task"][0].pop("option")
        service = TaskService(self.configs, self.bus, old)
        service.reload_interface(self.interface)
        self.assertEqual(["collect"], _task(service, "t1").unread_options)
        other = ConfigItem(
            "Other",
            "other",
            [TaskItem("Daily", "t3", True, {})],
            [],
            "B",
            interface_task_list_materialized=True,
        )
        self.configs.save_config("other", other)
        self.assertTrue(self.configs.select("other"))
        interface = _interface()
        interface["task"][0]["option"] = ["different"]
        interface["option"]["different"] = {"cases": [{"name": "v"}]}
        service.reload_interface(interface)
        self.assertEqual(
            {"different": {"value": "v"}}, _task(service, "t3").task_option
        )
        config = self.configs.get_config(self.config_id)
        assert config is not None
        original = config.tasks[3]
        self.assertEqual({"collect": {"value": "Yes"}}, original.task_option)

    def test_dot_clears_only_after_user_opens_form(self):
        service = TaskService(self.configs, self.bus, self.interface)
        options = OptionService(service, self.bus)
        signals = ViewSignalBus()
        self.bus.task_updated.connect(
            signals.task_modified.emit, Qt.ConnectionType.QueuedConnection
        )
        self.bus.options_loaded.connect(
            signals.options_loaded.emit, Qt.ConnectionType.QueuedConnection
        )
        coordinator = Mock(
            spec=ServiceCoordinator,
            tasks=TaskFacade(service),
            options=OptionFacade(options),
            view_signals=signals,
            runtime=SimpleNamespace(
                is_running=False, task_status=lambda _: None, events=RuntimeSignals()
            ),
            interface_api=SimpleNamespace(data=self.interface),
        )
        rows = TaskDragListWidget(coordinator)
        panel = OptionWidget(coordinator)
        self.addCleanup(rows.close)
        self.addCleanup(panel.close)
        rows.task_opened.connect(panel.on_task_opened)
        rows.resize(340, 320)
        rows.show()
        panel.show()

        def wait_until(predicate):
            for _ in range(100):
                if predicate():
                    return
                QTest.qWait(20)
            self.fail("等待任务列表或选项面板刷新超时")

        wait_until(lambda: not rows._loading_tasks)
        row = rows._task_widgets["t1"]
        dot = row._new_options_dot
        assert dot is not None
        self.assertTrue(dot.isVisible())
        self.assertIn("领取奖励", dot.toolTip())
        self.assertEqual(row.width(), dot.geometry().right() + 1)
        QTest.mouseClick(row.checkbox, Qt.MouseButton.LeftButton)
        rows.select_item("t1")
        wait_until(lambda: "collect" in panel.option_form_widget.option_items)
        self.assertTrue(dot.isVisible())
        QTest.mouseClick(row.name_label, Qt.MouseButton.LeftButton)
        wait_until(dot.isHidden)
        self.assertEqual([], self.configs.get_current_config().tasks[3].unread_options)
        second = rows._task_widgets["t2"]
        QTest.mouseClick(second.name_label, Qt.MouseButton.LeftButton)
        assert second._new_options_dot is not None
        self.assertTrue(second._new_options_dot.isVisible())
        wait_until(second._new_options_dot.isHidden)
