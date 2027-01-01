"""Read the title, version, cover candidates and local notes for one editor revision."""

import re
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from app.desktop.contracts import EditorTarget, UpdateKind, UpdateOutcome


@dataclass(frozen=True, slots=True)
class DashboardResource:
    target: EditorTarget
    directory: Path
    title: str
    subtitle: str
    version: str
    icon: str
    note: tuple[str, str] | None

    def cover_candidates(self, requested: str):
        custom = str(requested or "").strip()
        if custom:
            yield Path(custom)
        names = ("dashboard.jpg", "dashboard.jpeg", "dashboard.png", "dashboard.webp")
        for name in names:
            yield self.directory / name
        if self.icon:
            yield self.directory / self.icon
        for name in (*names, "logo.png"):
            yield Path(name)


def _subtitle(description):
    text = " ".join(
        line.strip() for line in str(description or "").splitlines() if line.strip()
    )
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return re.sub(r"[*_~\x60]+", "", text).strip()


class DashboardViewModel(QObject):
    changed = Signal(object)
    notes_changed = Signal(object)

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.services = services
        self.state: DashboardResource
        services.view_signals.config_changed.connect(self.refresh)
        services.updates.completed.connect(self._check)
        self.refresh()

    def refresh(self):
        interface = self.services.interface_api
        metadata = interface.header_metadata()
        self.state = DashboardResource(
            self.services.tasks.target,
            interface.directory,
            interface.resolve_display_name(""),
            _subtitle(metadata["description"]),
            metadata["version"],
            metadata["icon"],
            interface.latest_note(),
        )
        self.changed.emit(self.state)

    def _check(self, result):
        if (
            result.stale
            or result.target.kind == UpdateKind.APPLICATION
            or result.outcome not in (UpdateOutcome.CURRENT, UpdateOutcome.AVAILABLE)
            or result.target.directory != self.state.directory
            or self.services.tasks.target != self.state.target
        ):
            return
        note = self.services.interface_api.latest_note()
        if note != self.state.note:
            self.state = replace(self.state, note=note)
            self.notes_changed.emit(note)

    def start(self, command):
        if command and self.services.tasks.target == self.state.target:
            command(self.state.target)
