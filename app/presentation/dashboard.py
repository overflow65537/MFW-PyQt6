"""Read the title, version, cover candidates and local notes for one editor revision."""

import re
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from app.desktop.contracts import EditorTarget, UpdateKind, UpdateOutcome
from app.utils.release_notes import load_release_notes, resolve_project_name


@dataclass(frozen=True, slots=True)
class DashboardResource:
    target: EditorTarget
    directory: Path
    project: str
    title: str
    subtitle: str
    version: str
    icon: str
    note: tuple[str, str] | None

    def cover(self, requested: str):
        custom = str(requested or "").strip()
        if custom and Path(custom).is_file():
            return Path(custom)
        names = ("dashboard.jpg", "dashboard.jpeg", "dashboard.png", "dashboard.webp")
        candidates = [self.directory / name for name in names]
        if self.icon:
            candidates.append(self.directory / self.icon)
        candidates.extend(Path.cwd() / name for name in (*names, "logo.png"))
        return next((path for path in candidates if path.is_file()), None)


def _subtitle(description):
    text = " ".join(
        line.strip() for line in str(description or "").splitlines() if line.strip()
    )
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return re.sub(r"[*_~\x60]+", "", text).strip()


def _latest(project):
    return next(iter(load_release_notes(project).items()), None)


class DashboardViewModel(QObject):
    changed = Signal(object)
    notes_changed = Signal(object)

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services
        self.state = None
        services.view_signals.config_changed.connect(self.refresh)
        services.updates.completed.connect(self._check)
        self.refresh()

    def refresh(self):
        metadata = self.services.tasks.interface
        interface = self.services.interface_api
        project = resolve_project_name(metadata)
        self.state = DashboardResource(
            self.services.tasks.target,
            Path(interface.path).resolve().parent if interface.path else Path.cwd(),
            project,
            interface.resolve_display_name(""),
            _subtitle(metadata.get("description")),
            str(metadata.get("version") or "").strip(),
            str(metadata.get("icon") or "").strip(),
            _latest(project),
        )
        self.changed.emit(self.state)

    def _check(self, result):
        if (
            result.target.kind == UpdateKind.APPLICATION
            or result.outcome not in (UpdateOutcome.CURRENT, UpdateOutcome.AVAILABLE)
            or result.target.directory != self.state.directory
            or self.services.tasks.target != self.state.target
        ):
            return
        note = _latest(self.state.project)
        if note != self.state.note:
            self.state = replace(self.state, note=note)
            self.notes_changed.emit(note)

    def start(self, command):
        if command and self.services.tasks.target == self.state.target:
            command(self.state.target)
