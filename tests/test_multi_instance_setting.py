import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from app.common.config import cfg
from app.desktop.contracts import RuntimeSnapshot, RuntimeState
from app.presentation.task.config_list import ConfigListViewModel
from app.presentation.task.run_controls import derive_run_controls
from app.view.task_interface.components.list_widget import ConfigListWidget


class MultiInstanceSettingTests(unittest.TestCase):
    def test_multi_instance_defaults_to_disabled(self):
        self.assertFalse(cfg.multi_instance_enabled.defaultValue)

    def test_background_execution_locks_management_but_allows_return_to_runner(self):
        for multi in (False, True):
            for current in ("config-a", "config-b"):
                state = derive_run_controls(
                    RuntimeSnapshot(
                        current,
                        RuntimeState.RUNNING
                        if current == "config-a"
                        else RuntimeState.IDLE,
                        frozenset({"config-a"}),
                        multi,
                    )
                )
                self.assertEqual(state.can_manage_configs, multi)
                self.assertTrue(state.can_select("config-a"))
                self.assertEqual(state.can_select("config-b"), multi)
                self.assertEqual(state.enabled, multi or current == "config-a")
                self.assertEqual(state.editable, current != "config-a")

    def test_rejected_switch_restores_current_list_selection(self):
        select_current = Mock()
        harness = Mock(
            spec=ConfigListWidget,
            _permissions=None,
            configs=ConfigListViewModel(
                SimpleNamespace(current_config_id="config-a"),
                activate=Mock(return_value=False),
                state=Mock(),
                add=Mock(),
                remove=Mock(),
            ),
            tr=str,
            _select_config_by_id=select_current,
        )

        ConfigListWidget._on_item_selected_to_service(harness, "config-b")

        select_current.assert_called_once_with("config-a")

    def test_locked_list_ignores_user_selection_and_restores_current(self):
        select_config = Mock()
        select_current = Mock()
        harness = Mock(
            spec=ConfigListWidget,
            _permissions=derive_run_controls(
                RuntimeSnapshot(
                    "config-a", RuntimeState.RUNNING, frozenset({"config-a"})
                )
            ),
            configs=ConfigListViewModel(
                SimpleNamespace(current_config_id="config-a"),
                activate=select_config,
                state=Mock(),
                add=Mock(),
                remove=Mock(),
            ),
            tr=str,
            _select_config_by_id=select_current,
        )

        ConfigListWidget._on_item_selected_to_service(harness, "config-b")

        select_config.assert_not_called()
        select_current.assert_called_once_with("config-a")


if __name__ == "__main__":
    unittest.main()
