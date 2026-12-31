"""Credential revision and display-only state. No cached check can start or skip an update."""

from pathlib import Path

from cryptography.fernet import InvalidToken
from PySide6.QtCore import QObject, Signal, Slot

from app.common.config import cfg
from app.update.models import (
    CdkState,
    CdkStatus,
    UpdateKind,
    UpdateOutcome,
    UpdateRequest,
    UpdateResult,
)
from app.utils.crypto import crypto_manager
from app.utils.logger import logger
from app.utils.release_notes import ensure_release_note, save_release_note

from .update_request import query_for


def migrate_github_token() -> None:
    """Upgrade legacy preferences once on startup, never on settings page render."""
    value = cfg.get(cfg.github_api_key)
    if not isinstance(value, str) or not value.strip():
        return
    try:
        if not crypto_manager.is_encrypted_text(value):
            cfg.set(cfg.github_api_key, crypto_manager.encrypt_text(value.strip()))
    except (OSError, ValueError, TypeError, InvalidToken, RuntimeError):
        logger.warning("迁移 GitHub API Key 到加密存储失败")


class UpdateState(QObject):
    versions_changed = Signal()
    cdk_changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.revision = 0
        self.generation = 0
        self._cdks: dict[str, CdkStatus] = {}
        self._versions: dict[tuple, UpdateResult] = {}
        cfg.Mcdk.valueChanged.connect(self._credential_changed)
        for item in (
            cfg.force_github,
            cfg.multi_resource_adaptation,
            cfg.resource_update_channel,
            cfg.github_api_key,
            cfg.proxy,
            cfg.http_proxy,
            cfg.socks5_proxy,
        ):
            item.valueChanged.connect(self._invalidate)

    @Slot()
    def _invalidate(self):
        self.generation += 1
        self._versions.clear()
        self.versions_changed.emit()

    @Slot()
    def _credential_changed(self):
        self.revision += 1
        self._cdks.clear()
        self._save_expiry(-1)
        self._invalidate()
        self.cdk_changed.emit()

    @staticmethod
    def _save_expiry(expiry: int):
        try:
            if cfg.get(cfg.cdk_expired_time) != expiry:
                cfg.set(cfg.cdk_expired_time, expiry)
        except (OSError, RuntimeError, ValueError):
            logger.warning("无法保存更新服务到期时间")

    def cdk(self, rid: str) -> CdkStatus | None:
        return self._cdks.get(rid.strip())

    def _store_cdk(self, request: UpdateRequest, status: CdkStatus | None):
        if (
            not status
            or status.revision != self.revision
            or status.rid != request.query.rid
            or request.query.force_github
            or not status.rid
        ):
            return
        self._cdks[status.rid] = status
        if status.state == CdkState.VALID and status.expires:
            self._save_expiry(status.expires)
        self.cdk_changed.emit()

    def version(self, directory, version, *, kind=UpdateKind.BUNDLE, interface: dict):
        project = (
            "MFW-PyQt6"
            if kind == UpdateKind.APPLICATION
            else str(interface.get("name", ""))
        )
        query = query_for(kind, interface, self.revision)
        return self._versions.get(
            (kind, Path(directory).resolve(), project, str(version), query)
        )

    def forget(self, directory: Path):
        self._versions = {
            key: value for key, value in self._versions.items() if key[1] != directory
        }
        self.versions_changed.emit()

    def record(self, request: UpdateRequest, result: UpdateResult):
        if result.stale:
            return
        self._store_cdk(request, result.cdk_status)
        target = request.target
        if result.outcome not in (UpdateOutcome.CURRENT, UpdateOutcome.AVAILABLE):
            return
        self._versions[request.cache_key] = result
        if result.release_note and result.version:
            if result.outcome == UpdateOutcome.AVAILABLE:
                save_release_note(target.project, result.version, result.release_note)
            elif result.version.lstrip("vV") == target.version.lstrip("vV"):
                ensure_release_note(target.project, target.version, result.release_note)
        self.versions_changed.emit()
