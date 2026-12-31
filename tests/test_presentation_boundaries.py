"""Scan every UI layer, including nested modules and relative imports."""

import ast
import subprocess
import sys
from importlib.util import resolve_name
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
LAYERS = ("core", "update", "desktop", "presentation", "view", "widget")

# Also catch service access through an injected object without an explicit import.
PRIVATE_DESKTOP_MEMBERS = {
    "_service",
    "_config_repo",
    "_task_service",
    "_config_service",
    "_option_service",
    "_schedule_service",
    "_active_runtime_context",
    "_instances",
    "_interface_path",
    "_interface_manager",
    "_core_signals",
    "_core_ui_bridge",
    "_context_provider",
}


def imports(tree, package):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                yield node.lineno, f"{module}.{alias.name}"
        elif isinstance(node, ast.Call) and node.args:
            if isinstance(node.func, ast.Name):
                dynamic = node.func.id in {"import_module", "__import__"}
            else:
                dynamic = (
                    isinstance(node.func, ast.Attribute)
                    and node.func.attr == "import_module"
                )
            if not dynamic:
                continue
            name = node.args[0]
            if isinstance(name, ast.Constant) and isinstance(name.value, str):
                yield node.lineno, resolve_name(name.value, package)


def under(name, *prefixes):
    return any(name == base or name.startswith(base + ".") for base in prefixes)


def forbidden(layer, name):
    if layer == "core" and under(name, "app.update"):
        return True
    if layer in {"core", "update"}:
        return under(
            name,
            "app.desktop",
            "app.presentation",
            "app.view",
            "app.widget",
            "app.common.signal_bus",
            "app.common.config",
            "PySide6",
            "PyQt6",
            "qasync",
            "qfluentwidgets",
        )
    if layer == "desktop":
        return under(
            name, "app.view", "app.widget", "app.presentation", "qfluentwidgets"
        )
    if under(
        name,
        "maa",
        "app.core.runner",
        "app.core.core",
        "app.core.service",
        "app.core.device",
        "app.core.config",
        "app.update",
        "app.utils.local_update",
        "app.utils.archive_seven",
    ):
        return True
    if layer == "widget":
        return under(
            name,
            "app.desktop",
            "app.view",
            "app.presentation",
            "app.core",
            "app.common.config",
            "app.common.signal_bus",
        )
    if under(name, "app.desktop"):
        if under(name, "app.desktop.facade", "app.desktop.contracts"):
            return False
        # Window assembly and the archive dialogs use explicit desktop entry points.
        return layer != "view" or not under(
            name,
            "app.desktop.coordinator.ServiceCoordinator",
            "app.desktop.announcements.read_announcement",
            "app.desktop.archive_service.ArchiveService",
            "app.desktop.log_archive",
            "app.desktop.lifetime.DesktopShutdown",
            "app.desktop.startup.StartupFlow",
            "app.desktop.bundles.BundleError",
        )
    return layer == "presentation" and under(
        name,
        "PySide6.QtWidgets",
        "PySide6.QtGui",
        "qfluentwidgets",
        "app.view",
        "app.widget",
        "app.common.config",
        "app.common.signal_bus",
        "app.utils.release_notes",
    )


def violations(layer, package, source):
    tree = ast.parse(source, filename=package)
    for line, name in imports(tree, package):
        if forbidden(layer, name):
            yield line, name
    if layer in {"view", "presentation", "widget"}:
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in PRIVATE_DESKTOP_MEMBERS:
                yield node.lineno, node.attr
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in {"getattr", "setattr", "hasattr", "delattr"}
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value in PRIVATE_DESKTOP_MEMBERS
            ):
                yield node.lineno, node.args[1].value
    if layer == "presentation":
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Attribute):
                call = node.func.attr
            elif isinstance(node.func, ast.Name):
                call = node.func.id
            else:
                continue
            if call in {
                "open",
                "read_text",
                "write_text",
                "read_bytes",
                "write_bytes",
                "is_file",
                "is_dir",
                "iterdir",
                "glob",
                "mkdir",
                "unlink",
            }:
                yield node.lineno, call


@pytest.mark.parametrize(
    ("package", "source"),
    [
        ("presentation/task", "from PySide6 import QtWidgets"),
        ("presentation/task", "from PySide6.QtWidgets import QWidget"),
        ("presentation/task", "import qfluentwidgets as qfw"),
        ("presentation/task", "from app import view"),
        ("presentation/task", "from ...widget import Dialog"),
        ("presentation/task", "from ...desktop import config_service"),
        ("presentation/task", "from app.desktop.instances import InstanceManager"),
        ("presentation/task", "from app.core import runner"),
        ("presentation/task", "from app.core.runner.maafw import MaaFW"),
        ("presentation", "Path(cover).is_file()"),
        ("presentation", "open(note).read()"),
        ("view/home", "import app.desktop.task_service as tasks"),
        ("view/home", "importlib.import_module('app.core.runner')"),
        ("view/home", "from ...desktop.coordinator import _CoreUiSignalBridge"),
        ("view/home", 'getattr(services, "_interface_path", None)'),
        ("view/home", "services._instances.get(config_id)"),
        ("presentation/task", "tasks._service.save()"),
        ("widget", "from ..view import MainWindow"),
        ("desktop/facade", "from ...presentation import DashboardViewModel"),
        ("core/runner", "from ...common import signal_bus"),
        ("core", "from PySide6 import QtCore"),
        ("core", "from ..update import engine"),
        ("update/providers", "from ...common import config"),
        ("update", "import app.desktop.contracts"),
        ("update", "import qfluentwidgets"),
        ("update", "from PySide6 import QtCore"),
        ("view", "from ..update.engine import update"),
        ("view", "from app.utils.local_update import pending_update"),
        ("presentation", "import app.update.models"),
    ],
)
def test_forbidden_dependency_examples(package, source):
    parts = package.split("/")
    assert list(violations(parts[0], ".".join(["app", *parts]), source))


@pytest.mark.parametrize("layer", LAYERS)
def test_dependency_direction(layer):
    files = sorted((APP / layer).rglob("*.py"))
    assert files
    if layer == "core":
        files.extend([APP / "cli.py", APP / "agent_worker.py"])
    if layer == "presentation":
        assert APP / layer / "task/run_controls.py" in files
    errors = []
    for path in files:
        relative = path.relative_to(ROOT)
        package = ".".join(relative.parent.parts)
        for line, name in violations(
            layer, package, path.read_text(encoding="utf-8-sig")
        ):
            errors.append(f"{relative}:{line}: {name}")
    assert not errors, errors


def test_update_import_is_headless_and_does_not_initialize_storage(tmp_path):
    # Import in a fresh interpreter. An earlier GUI test must not mask a
    # transitive import of global settings, logging or Qt in the engine.
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            """
import sys
sys.path.insert(0, sys.argv[1])
class Block:
    @staticmethod
    def find_spec(fullname, *_):
        if fullname.startswith(("PySide6", "PyQt6", "qasync", "qfluentwidgets",
                                "app.desktop", "app.presentation", "app.view", "app.widget",
                                "app.common.config", "app.common.signal_bus", "app.utils.logger")):
            raise AssertionError("unexpected desktop import: " + fullname)
sys.meta_path.insert(0, Block)
from app.update.engine import check, update
""",
            str(ROOT),
        ],
        cwd=tmp_path,
        check=True,
        timeout=30,
    )
    assert not list(tmp_path.iterdir())
