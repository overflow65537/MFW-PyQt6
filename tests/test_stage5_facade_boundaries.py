import ast
import inspect
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtWidgets import QApplication

from app.desktop.coordinator import ServiceCoordinator, _CoreUiSignalBridge
from app.desktop.facade.runtime_facade import RuntimeFacade
from app.desktop.schedule_service import ScheduleEntry, ScheduleService
from app.desktop.signals import ViewSignalBus

PROJECT_ROOT = Path(__file__).resolve().parents[1]
VIEW_ROOT = PROJECT_ROOT / "app" / "view"
SERVICE_ROOT = PROJECT_ROOT / "app" / "core" / "service"


class Stage5ArchitectureGuardTests(unittest.TestCase):
    def test_services_do_not_import_global_ui_signal_bus(self):
        violations: list[str] = []
        for file_path in SERVICE_ROOT.rglob("*.py"):
            tree = ast.parse(file_path.read_text(encoding="utf-8"), str(file_path))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.ImportFrom)
                    and node.module == "app.common.signal_bus"
                ):
                    violations.append(
                        f"{file_path.relative_to(PROJECT_ROOT).as_posix()}:{node.lineno}"
                    )
        self.assertEqual([], violations)

    def test_views_do_not_access_internal_services_or_runners(self):
        forbidden = {
            "config_service",
            "task_service",
            "schedule_service",
            "task_runner",
            "config_repo",
            "run_manager",
            "maafw",
            "_connect",
        }
        violations: list[str] = []
        for file_path in VIEW_ROOT.rglob("*.py"):
            tree = ast.parse(file_path.read_text(encoding="utf-8"), str(file_path))
            relative = file_path.relative_to(PROJECT_ROOT).as_posix()
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr in forbidden:
                    violations.append(f"{relative}:{node.lineno}: .{node.attr}")
                if isinstance(node, ast.ImportFrom) and node.module:
                    if node.module.startswith(
                        ("app.core.service", "app.core.runner")
                    ):
                        violations.append(
                            f"{relative}:{node.lineno}: {node.module}"
                        )
                    tail = node.module.rsplit(".", 1)[-1]
                    if tail in forbidden:
                        violations.append(f"{relative}:{node.lineno}: {node.module}")
        self.assertEqual([], violations)

    def test_coordinator_transition_properties_are_removed(self):
        tree = ast.parse(inspect.getsource(ServiceCoordinator))
        method_names = {
            node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
        }
        self.assertTrue(
            {
                "config_service",
                "task_service",
                "schedule_service",
                "task_runner",
            }.isdisjoint(method_names)
        )


class ScheduleBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_schedule_notifications_are_structured_service_signals(self):
        backend = SimpleNamespace(is_supported=False)
        with patch(
            "app.desktop.schedule_service.get_system_scheduler_backend",
            return_value=backend,
        ):
            service = ScheduleService()
        received: list[tuple[str, str]] = []
        service.notification_requested.connect(
            lambda level, message: received.append((level, message))
        )

        service._log_info("saved")
        service._log_warning("failed")

        self.assertEqual([("info", "saved"), ("warning", "failed")], received)

    def test_schedule_changes_are_copied_to_view_signal_bus(self):
        view_signals = ViewSignalBus()
        bridge = _CoreUiSignalBridge(view_signals, lambda: (None, None))
        received: list[list[ScheduleEntry]] = []
        view_signals.schedules_changed.connect(received.append)
        entry = ScheduleEntry.from_dict(
            {
                "entry_id": "schedule-1",
                "config_id": "config-1",
                "name": "demo",
                "schedule_type": "single",
                "params": {},
                "force_start": False,
                "enabled": True,
                "created_at": "2026-08-13T12:00:00",
            }
        )

        bridge.forward_schedules_changed([entry])

        self.assertEqual("schedule-1", received[0][0].entry_id)
        self.assertIsNot(entry, received[0][0])


class ConfigFacadeBundleTests(unittest.TestCase):
    def test_bundle_repair_preserves_unrelated_paths_including_offline_directories(self):
        from app.desktop.resource_migration import migrated_index

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir).resolve()
            valid = root / "bundle" / "valid"
            valid.mkdir(parents=True)
            (valid / "interface.json").write_text("{}", encoding="utf-8")
            index = {"bundle": {
                "old": {"name": "old", "path": "./"},
                "broken": {"name": "broken", "path": "./missing"},
                "valid": {"name": "valid", "path": "./bundle/valid"},
            }}
            result = migrated_index(index, root, "new", root / "bundle" / "new")
            self.assertEqual(index["bundle"]["broken"], result["bundle"]["broken"])
            for key in ("old", "new"):
                self.assertEqual("./bundle/new", result["bundle"][key]["path"])
            self.assertEqual(index["bundle"]["valid"], result["bundle"]["valid"])
            self.assertEqual("./", index["bundle"]["old"]["path"])


class RuntimeFacadeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.context = SimpleNamespace(config_id="A", run_task=object(), current_task="a",
                                       is_running=True, stop=AsyncMock(return_value=True),
                                       monitor=Mock(), logs=Mock(), subscribe=AsyncMock(),
                                       unsubscribe=AsyncMock(), core=Mock(), statuses={"a":"running"})
        self.manager = Mock(start_result=AsyncMock(return_value=True))
        self.facade = RuntimeFacade(lambda: self.context, self.manager)

    async def test_runtime_operations_capture_origin_before_await(self):
        run = self.facade.request_start("A", "a")
        stop = self.facade.stop()
        origin = self.context
        self.context = SimpleNamespace(config_id="B")
        self.assertTrue(await run)
        self.assertTrue(await stop)
        origin.stop.assert_awaited_once_with(manual=True)
        self.manager.start_result.assert_awaited_once_with("A", "a", start_task_id=None, clear_logs=False)

    async def test_stale_stop_cannot_cancel_next_run(self):
        stop = self.facade.stop()
        self.context.run_task = object()
        self.assertFalse(await stop)
        self.context.stop.assert_not_awaited()

    def test_context_lookup_and_monitor_are_explicit(self):
        endpoint = self.facade.preview()
        self.assertIs(endpoint.subscribe, self.context.subscribe)
        self.assertIs(endpoint.unsubscribe, self.context.unsubscribe)
        self.assertIs(self.facade.monitor, self.context.monitor)
        self.assertIs(endpoint.click, self.context.core.click)
        self.assertFalse(hasattr(endpoint, "maafw"))
        self.assertEqual("a", self.facade.current_running_task_id)
        self.facade.clear_logs()
        self.context.logs.clear.assert_called_once_with()
        self.assertTrue(self.facade.is_running)
        self.assertEqual("running", self.facade.task_status("a"))
        self.assertIsNone(self.facade.task_status("b"))
        self.facade.submit_resource_run_confirmation({"config_id":"B"}, True)
        self.manager.answer.assert_called_once_with({"config_id":"B"},True)
