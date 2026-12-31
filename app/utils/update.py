#   This file is part of MFW-ChainFlow Assistant.

#   MFW-ChainFlow Assistant is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as published
#   by the Free Software Foundation, either version 3 of the License,
#   or (at your option) any later version.

#   MFW-ChainFlow Assistant is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty
#   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See
#   the GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with MFW-ChainFlow Assistant. If not, see <https://www.gnu.org/licenses/agpl-3.0.html>.

#   Contact: err.overflow@gmail.com
#   Copyright (C) 2024-2025  MFW-ChainFlow Assistant. All rights reserved.

"""
MFW-ChainFlow Assistant
MFW-ChainFlow Assistant 更新单元
作者:overflow65537
"""

from threading import Event

from PySide6.QtCore import QThread, Signal

from app.desktop.update_messages import describe
from app.desktop.update_request import prepare_request
from app.update import engine
from app.update.models import Stage, UpdateOutcome, UpdateResult, UpdateSource
from app.utils.logger import logger


class Update(QThread):
    progress = Signal(object, object)
    notice = Signal(str, str)
    reported = Signal(object)
    released = Signal()

    def __init__(self, target, interface, *, quiet=False, request=None):
        super().__init__()
        self.target = target
        self.request = request or prepare_request(target, interface)
        self.quiet = quiet
        self.result = None
        self.files_released = False
        self._stopped = Event()

    def stop(self):
        self._stopped.set()

    def run(self):
        try:
            if self.target.source == UpdateSource.CHECK:
                result = engine.check(self.request, cancelled=self._stopped.is_set)
            else:
                result = engine.update(
                    self.request,
                    cancelled=self._stopped.is_set,
                    progress=self._progress,
                )
            self.result = describe(result)
        except Exception as exc:  # noqa: BLE001 - settle the worker without logging URLs
            logger.error("更新异常 %s %s", self.target.operation_id, type(exc).__name__)
            self.result = UpdateResult(
                self.target, UpdateOutcome.FAILED, self.tr("Failed to update")
            )
        finally:
            if self.result:
                if not self.quiet and self.target.source != UpdateSource.CHECK:
                    if self.result.outcome == UpdateOutcome.FAILED:
                        self.notice.emit("error", self.result.message)
                    elif self.result.outcome == UpdateOutcome.CURRENT:
                        self.notice.emit("info", self.tr("Already up to date."))
                    elif self.result.outcome == UpdateOutcome.RESTART:
                        self.notice.emit("success", self.tr("Download complete"))
                self.reported.emit(self.result)
            self.files_released = True
            self.released.emit()

    def _progress(self, event):
        if event.stage in (Stage.DOWNLOAD, Stage.RELEASE):
            self.progress.emit(event.received, event.total)


class MultiResourceUpdate(Update):
    """Compatibility until the desktop queue accepts UpdateRequest directly."""
