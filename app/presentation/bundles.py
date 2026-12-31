"""Project resource selection and the shared update queue onto the bundle page."""

from pathlib import Path

from PySide6.QtCore import QObject, Signal

from app.desktop.contracts import UpdateKind, UpdateOutcome, UpdateSource
from app.presentation.updates import UpdateViewModel


class BundleViewModel(QObject):
    reset = Signal()
    selected = Signal()
    progress = Signal()
    notice = Signal(str, str)

    def __init__(self, services, parent=None):
        super().__init__(parent)
        self.catalog = services.bundles
        self.updates = services.updates
        self.queue = UpdateViewModel(self.updates, self)
        self.queue.changed.connect(self.progress)
        self.updates.completed.connect(self._result)
        self.updates.state.versions_changed.connect(self.progress)
        self.updates.state.cdk_changed.connect(self.progress)
        self.catalog.changed.connect(self.reload)
        services.view_signals.bundle_refreshed.connect(self._refresh_directory)
        services.view_signals.resources_enabled.connect(self._enabled)
        self.selection = None
        self.entries = {}
        self.reload()

    def reload(self):
        self.entries = (
            {entry.key: entry for entry in self.catalog.snapshot()}
            if self.catalog.enabled
            else {}
        )
        if self.selection not in self.entries:
            self.selection = None
        self.reset.emit()

    @property
    def current(self):
        return self.entries.get(self.selection)

    def select(self, key):
        if key in self.entries and self.selection != key:
            self.selection = key
            self.selected.emit()

    def _enabled(self):
        self.reload()
        for item in self.entries.values():
            self.check(item.key)

    def _refresh_directory(self, directory):
        affected = [
            e.key for e in self.entries.values() if e.directory == Path(directory)
        ]
        for key in affected:
            self.entries[key] = self.catalog.get(key)
        if affected:
            self.reset.emit()

    def row(self, entry):
        # A migrated and a legacy name can refer to a single physical tree.
        return next(
            (
                row
                for row in self.queue.bundles.values()
                if row.progress.target.directory == entry.directory
            ),
            None,
        )

    def latest(self, entry):
        result = self.updates.state.version(
            entry.directory, entry.version, interface=entry.interface or {}
        )
        return (
            result.version
            if result and result.outcome == UpdateOutcome.AVAILABLE
            else None
        )

    def cdk_status(self, entry):
        rid = (entry.interface or {}).get("mirrorchyan_rid")
        return self.updates.state.cdk(rid) if isinstance(rid, str) else None

    def check(self, key):
        item = self.entries.get(key)
        if self.catalog.enabled and item and item.interface and not self.row(item):
            self.updates.bundle(UpdateSource.CHECK, key, item.directory, item.interface)

    def update_all(self):
        if self.catalog.enabled and not self.queue.bundles:
            self.updates.bundles(UpdateSource.MANUAL, self.catalog.entries())

    def update(self, key):
        item = self.entries.get(key)
        if not self.catalog.enabled or not item:
            return
        if row := self.row(item):
            self.queue.cancel(row)
        elif item.interface:
            self.updates.bundle(
                UpdateSource.MANUAL, key, item.directory, item.interface
            )

    def _result(self, result):
        if (
            self.updates.closing
            or result.stale
            or result.target.kind != UpdateKind.BUNDLE
        ):
            return
        key = result.target.name
        entry = self.entries.get(key)
        if not entry or entry.directory != result.target.directory:
            return
        if result.outcome in (UpdateOutcome.AVAILABLE, UpdateOutcome.CURRENT):
            self.progress.emit()
        elif result.outcome == UpdateOutcome.RESTART:
            self.notice.emit(
                "info", self.tr("Restart required for bundle: {}").format(entry.title)
            )
        elif result.outcome == UpdateOutcome.CANCELLED:
            self.notice.emit(
                "info", self.tr("Update cancelled: {}").format(entry.title)
            )
