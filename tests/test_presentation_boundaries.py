"""Enforce dependency direction for every presentation package, including relative imports."""

import ast
from importlib.util import resolve_name
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PRESENTATION = ROOT / "app/presentation"


def imports(source, package):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                yield node.lineno, f"{module}.{alias.name}"


def forbidden(name):
    if name.startswith("app.desktop."):
        return not name.startswith(("app.desktop.facade.", "app.desktop.contracts."))
    return name.startswith(
        (
            "PySide6.QtWidgets",
            "PySide6.QtGui",
            "qfluentwidgets",
            "app.view",
            "app.widget",
            "app.core.runner",
            "app.core.core",
            "app.core.config.repository",
            "app.common.config",
            "app.common.signal_bus",
            "app.utils.update",
        )
    )


@pytest.mark.parametrize(
    "source",
    [
        "from PySide6 import QtWidgets",
        "from PySide6.QtWidgets import QWidget",
        "import qfluentwidgets as qfw",
        "from app import view",
        "from ...widget import Dialog",
        "from ...desktop import config_service",
        "from app.desktop.instances import InstanceManager",
        "from app.core import runner",
        "from app.core.runner.maafw import MaaFW",
    ],
)
def test_forbidden_dependency_examples(source):
    assert any(forbidden(name) for _, name in imports(source, "app.presentation.task"))


def test_presentation_uses_only_public_desktop_contracts():
    files = list(PRESENTATION.rglob("*.py"))
    if not files:
        pytest.skip("No presentation modules on the pre-migration baseline")
    violations = []
    for path in files:
        package = ".".join(path.parent.relative_to(ROOT).parts)
        for line, name in imports(path.read_text(encoding="utf-8-sig"), package):
            if forbidden(name):
                violations.append(f"{path.relative_to(ROOT)}:{line}: {name}")
    assert not violations, violations
