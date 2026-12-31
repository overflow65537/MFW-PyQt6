"""Project one desktop queue onto the two independent update surfaces."""

from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication, QObject, Signal, Slot

from app.desktop.contracts import (
    CdkState,
    CdkStatus,
    UpdateKind,
    UpdateProgress,
    UpdateSource,
    UpdateStage,
)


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
        elif state.stage == UpdateStage.VERIFY:
            text = self.tr("Verifying package...")
        elif state.stage == UpdateStage.INSTALL:
            text = self.tr("Preparing installation...")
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


def cdk_message(status: CdkStatus | None) -> str:
    if not status:
        return ""
    match status.state:
        case CdkState.EXPIRED:
            return QCoreApplication.translate("MirrorCdkLineEditCard", "Expired")
        case CdkState.INVALID:
            return QCoreApplication.translate("MirrorCdkLineEditCard", "Invalid CDK")
        case CdkState.QUOTA:
            return QCoreApplication.translate(
                "MirrorCdkLineEditCard", "Daily download limit reached"
            )
        case CdkState.MISMATCH:
            return QCoreApplication.translate(
                "MirrorCdkLineEditCard", "CDK does not cover {rid}"
            ).format(rid=status.rid)
        case CdkState.BLOCKED:
            return QCoreApplication.translate("MirrorCdkLineEditCard", "CDK blocked")
        case CdkState.UNREADABLE:
            return QCoreApplication.translate(
                "MirrorCdkLineEditCard", "Cannot read CDK"
            )
        case CdkState.UNSET:
            return QCoreApplication.translate(
                "MirrorCdkLineEditCard", "No CDK configured"
            )
        case CdkState.VALID:
            return QCoreApplication.translate("MirrorCdkLineEditCard", "CDK available")
        case _:
            return QCoreApplication.translate("MirrorCdkLineEditCard", "Unknown")
