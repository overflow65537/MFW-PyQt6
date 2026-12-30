import ast
import inspect
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from app.common.signal_bus import signalBus
from app.desktop.coordinator import ServiceCoordinator
from app.desktop.signals import ViewSignalBus
from app.desktop.signals import RuntimeSignals


PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUNNER_ROOT = PROJECT_ROOT / "app" / "core" / "runner"


class RunnerUiSignalBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_ready_is_scoped_to_the_bound_monitor(self):
        from app.desktop.runtime_context import RuntimeMonitorState

        a, b = RuntimeMonitorState(), RuntimeMonitorState()
        received = []
        b.ready_changed.connect(received.append)
        a.set_ready(True)
        self.assertEqual([], received)
        b.set_ready(True)
        b.set_ready(True)
        b.set_ready(False)
        self.assertEqual([True, False], received)
        self.assertFalse(hasattr(RuntimeSignals, "start_" + "button_status"))
        self.assertFalse(hasattr(signalBus, "start_" + "button_status"))


class RunnerArchitectureTests(unittest.TestCase):
    def test_telemetry_stays_on_core_private_path(self):
        source = inspect.getsource(ServiceCoordinator._connect_signals)
        self.assertNotIn("runner_events.telemetry.connect", source)
        self.assertFalse(hasattr(ViewSignalBus, "telemetry"))
        self.assertFalse(hasattr(RuntimeSignals, "telemetry"))

    def test_runner_does_not_depend_on_ui_signal_buses(self):
        violations: list[str] = []

        for file_path in RUNNER_ROOT.rglob("*.py"):
            source = file_path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(file_path))
            relative_path = file_path.relative_to(PROJECT_ROOT).as_posix()

            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.ImportFrom)
                    and node.module == "app.common.signal_bus"
                ):
                    violations.append(f"{relative_path}:{node.lineno}: signalBus import")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "app.common.signal_bus":
                            violations.append(
                                f"{relative_path}:{node.lineno}: signalBus import"
                            )
                elif isinstance(node, ast.Name) and node.id in {
                    "ViewSignalBus",
                    "signalBus",
                }:
                    violations.append(f"{relative_path}:{node.lineno}: {node.id}")
                elif isinstance(node, ast.Attribute) and node.attr == "fs_signal_bus":
                    violations.append(
                        f"{relative_path}:{node.lineno}: fs_signal_bus attribute"
                    )

        self.assertEqual(
            [],
            violations,
            msg="Runner 只能通过 RuntimeSignals/自身 Signal 上报运行时事件",
        )


if __name__ == "__main__":
    unittest.main()
