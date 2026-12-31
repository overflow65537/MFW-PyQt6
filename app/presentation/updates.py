"""Project one desktop queue onto the two independent update surfaces."""

from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal, Slot

from app.desktop.contracts import UpdateKind, UpdateProgress, UpdateSource


@dataclass(frozen=True, slots=True)
class UpdateRow:
    progress: UpdateProgress
    text: str
    action: str

    @property
    def enabled(self):
        return not self.progress.cancelling


class UpdateViewModel(QObject):
    changed = Signal()

    def __init__(self, updates, parent=None):
        super().__init__(parent)
        self.updates = updates
        self.application = None
        self.bundles = {}
        updates.changed.connect(self.refresh)
        self.refresh()

    @Slot()
    def refresh(self):
        application = None
        bundles = {}
        for state in self.updates.progress_snapshot:
            if state.target.source == UpdateSource.CHECK:
                continue
            if state.target.kind == UpdateKind.BUNDLE:
                bundles.setdefault(state.target.name, self._row(state))
            elif not application:
                application = self._row(state)
        if application != self.application or bundles != self.bundles:
            self.application = application
            self.bundles = bundles
            self.changed.emit()

    def _row(self, state):
        if state.cancelling:
            text = self.tr("Cancelling...")
        elif not state.active:
            text = self.tr("Queued")
        elif state.total:
            text = f"{min(100, state.received * 100 // state.total)}%"
        else:
            text = self.tr("Updating...")
        return UpdateRow(
            state, text, self.tr("Stop update") if not state.cancelling else text
        )

    def cancel(self, row):
        return bool(
            row
            and row.enabled
            and self.updates.cancel(row.progress.target.operation_id)
        )
