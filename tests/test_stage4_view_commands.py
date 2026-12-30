import unittest
from unittest.mock import Mock

from app.core.item import ConfigItem, TaskItem
from app.desktop.config_service import ConfigService
from app.desktop.contracts import EditorTarget
from app.desktop.signals import EditorSignals
from app.desktop.task_service import TaskService
from app.view.task_interface.components.list_widget import TaskDragListWidget


class _ConfigStore:
    def __init__(self, config: ConfigItem):
        self.current_config_id = config.item_id
        self.config = config
        self.update_calls = 0

    def accepts(self, target):
        return target == EditorTarget(self.current_config_id, 1)

    def get_config(self, config_id: str):
        return self.config if config_id == self.config.item_id else None

    def update_config(self, config_id: str, config: ConfigItem) -> bool:
        self.update_calls += 1
        self.config = config
        return True


class Stage4ServiceCommandTests(unittest.TestCase):
    def test_task_checked_persists_and_emits_once(self):
        task = TaskItem("demo", "task-1", False, {})
        config = ConfigItem("config", "config-1", [task], [], "bundle")
        store = _ConfigStore(config)
        service = TaskService.__new__(TaskService)
        service.config_service = store
        service.interface = {"task": [{"name": "demo"}]}
        service.current_tasks = [task]
        service.signal_bus = EditorSignals()
        received: list[TaskItem] = []
        service.signal_bus.task_updated.connect(received.append)

        self.assertTrue(service.set_checked(EditorTarget("config-1", 1), ["task-1"], True))

        self.assertEqual(1, store.update_calls)
        self.assertTrue(store.config.tasks[0].is_checked)
        self.assertEqual(["task-1"], [item.item_id for item in received])

    def test_config_rename_is_owned_by_service(self):
        config = ConfigItem("old", "config-1", [], [], "bundle")

        class _Service:
            def __init__(self):
                self.update_calls = 0

            def get_config(self, config_id: str):
                return config if config_id == config.item_id else None

            def update_config(self, config_id: str, item: ConfigItem) -> bool:
                self.update_calls += 1
                return True

        service = _Service()
        self.assertTrue(ConfigService.rename_config(service, "config-1", " new "))
        self.assertEqual("new", config.name)
        self.assertEqual(1, service.update_calls)

    def test_config_selection_save_failure_restores_previous_id(self):
        repo = Mock()
        repo.load_main_config.return_value = {
            "curr_config_id": "config-a",
            "config_list": ["config-a", "config-b"],
        }
        repo.save_main_config.return_value = False
        service = ConfigService(repo, EditorSignals())
        received: list[str] = []
        service.signal_bus.config_changed.connect(received.append)

        self.assertFalse(service.select("config-b"))
        repo.save_main_config.assert_called_once()

        self.assertEqual("config-a", service.current_config_id)
        self.assertEqual([], received)


class _Checkbox:
    def __init__(self):
        self.checked = True
        self.block_calls: list[bool] = []

    def blockSignals(self, blocked: bool):
        self.block_calls.append(blocked)

    def setChecked(self, checked: bool):
        self.checked = checked


class _Rows:
    def __init__(self):
        self.calls = []

    def set_checked(self, target, keys, checked):
        self.calls.append((target, keys, checked))
        return False


class Stage4ViewCommandTests(unittest.TestCase):
    def test_checkbox_failure_rolls_back_without_recursive_signal(self):
        task = TaskItem("demo", "task-1", False, {})
        checkbox = _Checkbox()
        rows = _Rows()
        widget = type("_Widget", (), {"checkbox": checkbox, "task": task, "target": "A"})()
        view = type(
            "_View",
            (),
            {
                "rows": rows, "_editable": True,
                "_task_widgets": {"task-1": widget},
            },
        )()

        TaskDragListWidget._on_task_checkbox_changed(view, "A", "task-1", True)

        self.assertEqual([("A", ["task-1"], True)], rows.calls)
        self.assertFalse(checkbox.checked)
        self.assertEqual([True, False], checkbox.block_calls)


if __name__ == "__main__":
    unittest.main()
