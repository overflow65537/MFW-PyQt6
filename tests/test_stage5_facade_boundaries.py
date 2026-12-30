import ast
import inspect
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtWidgets import QApplication

from app.desktop.coordinator import _CoreUiSignalBridge, ServiceCoordinator
from app.desktop.facade.config_facade import ConfigFacade
from app.desktop.facade.runtime_facade import RuntimeFacade
from app.desktop.signals import ViewSignalBus
from app.desktop.schedule_service import ScheduleEntry, ScheduleService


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


class _FakeConfigStore:
    def __init__(self):
        self.loaded = False
        self.bundles = {
            "old": {"name": "old", "path": "./"},
            "valid": {"name": "valid", "path": "./bundle/valid"},
        }

    def load_main_config(self):
        self.loaded = True
        return True

    def list_bundles(self):
        return list(self.bundles)

    def get_bundle(self, name):
        if name not in self.bundles:
            raise FileNotFoundError(name)
        return self.bundles[name]

    def update_bundle(self, name, path, display_name=None):
        self.bundles[name] = {
            "name": display_name or self.bundles.get(name, {}).get("name", name),
            "path": path,
        }
        return True

    def delete_bundle(self, name):
        self.bundles.pop(name, None)
        return True


class ConfigFacadeBundleTests(unittest.TestCase):
    def test_load_and_bundle_path_repair_stay_behind_facade(self):
        original_cwd = Path.cwd()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "bundle" / "valid").mkdir(parents=True)
            (root / "bundle" / "valid" / "interface.json").write_text(
                "{}", encoding="utf-8"
            )
            (root / "bundle" / "new").mkdir(parents=True)
            store = _FakeConfigStore()
            facade = ConfigFacade(
                store,  # type: ignore[arg-type]
                SimpleNamespace(main_config_path=root / "multi_config.json"),  # type: ignore[arg-type]
                lambda directory: (
                    directory / "interface.json"
                    if (directory / "interface.json").is_file()
                    else None
                ),
            )
            try:
                os.chdir(root)
                self.assertTrue(facade.load_main_config())
                results = facade.repair_bundle_paths("new", root / "bundle" / "new")
            finally:
                os.chdir(original_cwd)

        self.assertTrue(store.loaded)
        self.assertEqual({"new": True, "old": True}, results)
        self.assertEqual("./bundle/new", store.bundles["new"]["path"])
        self.assertEqual("./bundle/valid", store.bundles["valid"]["path"])


class RuntimeFacadeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.context = SimpleNamespace(config_id="A", run_task=object(), current_task="a",
                                       is_running=True, stop=AsyncMock(return_value=True),
                                       monitor=Mock(), logs=Mock(), subscribe=AsyncMock(),
                                       unsubscribe=AsyncMock(), core=Mock(), statuses={"a":"running"})
        self.manager = Mock(start=AsyncMock(return_value=True))
        self.facade = RuntimeFacade(lambda: self.context, self.manager)

    async def test_runtime_operations_capture_origin_before_await(self):
        run = self.facade.run("a")
        stop = self.facade.stop()
        origin = self.context
        self.context = SimpleNamespace(config_id="B")
        self.assertTrue(await run)
        self.assertTrue(await stop)
        origin.stop.assert_awaited_once_with(manual=True)
        self.manager.start.assert_awaited_once_with("A", "a", start_task_id=None, clear_logs=False)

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
