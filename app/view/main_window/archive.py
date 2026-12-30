"""Present the archive dialog. Snapshot all GUI-owned data before submitting work."""

from pathlib import Path

from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QDesktopServices

from app.common.signal_bus import signalBus
from app.desktop.log_archive import ArchiveRequest, ArchiveResult
from app.utils.version_policy import resolve_resource_version
from app.view.main_window.log_zip_dialog import LogZipDialog


class ArchiveDialogController(QObject):
    def __init__(self, window, service, interface, snapshot):
        super().__init__(window)
        self.window = window
        self.service = service
        self.interface = interface
        self.snapshot = snapshot
        self.dialog = None
        self.closed = False
        signalBus.request_log_zip.connect(self.show)
        service.preview_ready.connect(self._preview_ready)
        service.progress.connect(self._progress)
        service.finished.connect(self._finished)

    def show(self):
        if self.closed:
            return
        if self.dialog:
            self.dialog.raise_()
            self.dialog.activateWindow()
            if self.service.running:
                signalBus.info_bar_requested.emit(
                    "warning", self.tr("Log is being packaged, please wait...")
                )
            return
        self.dialog = dialog = LogZipDialog(self.window)
        dialog.previewRequested.connect(self.preview)
        dialog.startRequested.connect(self.start)
        dialog.cancelRequested.connect(self.service.cancel)
        dialog.finished.connect(self.dismiss)
        dialog.open()

    def dismiss(self):
        self.service.cancel_preview()
        if self.dialog:
            self.dialog.deleteLater()
            self.dialog = None

    def request(self, options):
        interface = self.interface.data
        return ArchiveRequest(
            options,
            str(interface.get("name") or ""),
            resolve_resource_version(interface=interface),
            self.snapshot() if options.include_live_images else (),
        )

    def preview(self, sequence, options):
        if self.dialog and not self.closed:
            self.service.preview(sequence, self.request(options))

    def _preview_ready(self, sequence, preview):
        if self.dialog and not self.closed:
            self.dialog.show_preview(sequence, preview)

    def start(self, options):
        if (
            not self.closed
            and self.dialog
            and self.service.start(self.request(options))
        ):
            self.dialog.set_running(True)
            self.dialog.update_progress(0, 1, self.tr("Preparing files..."))
            signalBus.log_zip_started.emit()

    def _progress(self, current, total, name):
        if self.dialog and not self.closed:
            self.dialog.update_progress(
                current, total, self.tr("Packing:") + " " + name if name else ""
            )

    def _finished(self, result: ArchiveResult):
        signalBus.log_zip_finished.emit()
        if self.closed:
            return
        if result.path is not None:
            message = self._build_log_zip_result_message(result.path, result.skipped)
            if self.dialog:
                self.dialog.set_finished(message, error=False)
            self._notify_log_zip_result(result.path, result.skipped)
            QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(result.path.parent.resolve()))
            )
            return
        level, message = {
            "missing": (
                "error",
                self.tr("Debug directory not found, cannot package logs."),
            ),
            "empty": (
                "warning",
                self.tr("No matching files were found for the selected options."),
            ),
            "cancelled": ("warning", self.tr("Log packaging cancelled.")),
        }.get(
            result.reason, ("error", self.tr("Log packaging failed:") + result.detail)
        )
        if self.dialog:
            self.dialog.set_finished(message, error=result.reason != "cancelled")
        signalBus.info_bar_requested.emit(level, message)

    def shutdown(self):
        self.closed = True
        self.service.cancel()
        if self.dialog:
            self.dialog.hide()
            self.dismiss()

    def _notify_log_zip_result(self, zip_path: Path, errors: tuple[str, ...]) -> None:
        """汇报日志打包结果并提示可能跳过的文件。"""
        if errors:
            preview = "; ".join(errors[:3])
            more_count = len(errors) - len(errors[:3])
            suffix = ""
            if more_count > 0:
                suffix = (
                    self.tr(", there are ")
                    + str(more_count)
                    + self.tr(" files not added")
                )
            signalBus.info_bar_requested.emit(
                "warning",
                self.tr("Log has been packaged, but some files failed to read:")
                + preview
                + suffix,
            )
            return

        signalBus.info_bar_requested.emit(
            "info", self.tr("Log has been packaged:") + str(zip_path.resolve())
        )

    def _build_log_zip_result_message(
        self, zip_path: Path, errors: tuple[str, ...]
    ) -> str:
        if errors:
            return self.tr("Packaging completed, but some files were skipped.")
        return self.tr("Packaging completed:") + str(zip_path.resolve())
