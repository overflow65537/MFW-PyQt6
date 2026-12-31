from cryptography.fernet import InvalidToken
from PySide6.QtCore import QCoreApplication, QSignalBlocker
from qfluentwidgets import (
    ComboBoxSettingCard,
    PrimaryPushSettingCard,
    SettingCardGroup,
    SwitchSettingCard,
)
from qfluentwidgets import FluentIcon as FIF

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.utils.crypto import crypto_manager
from app.utils.logger import logger
from app.view.setting_interface.widget.line_edit_card import (
    LineEditCard,
    MirrorCdkLineEditCard,
)
from app.view.setting_interface.widget.proxy_setting_card import ProxySettingCard


class UpdateSettings(SettingCardGroup):
    def __init__(self, services, reset, parent=None):
        super().__init__(
            QCoreApplication.translate("SettingInterface", "Update"), parent
        )
        self._service_coordinator = services
        self._updates = services.updates.state
        self._loaded_revision = None

        self.MirrorCard = MirrorCdkLineEditCard(
            icon=FIF.APPLICATION,
            title=QCoreApplication.translate("SettingInterface", "mirrorchyan CDK"),
            content=QCoreApplication.translate(
                "SettingInterface",
                "Optional. Use MirrorChyan for downloads and check CDK status when checking for updates.",
            ),
            holderText="",
            button_text=QCoreApplication.translate("SettingInterface", "About Mirror"),
            parent=self,
        )

        self.auto_update = SwitchSettingCard(
            FIF.UPDATE,
            QCoreApplication.translate(
                "SettingInterface", "Automatically update after startup"
            ),
            QCoreApplication.translate(
                "SettingInterface",
                "Automatically download and apply updates once available",
            ),
            configItem=cfg.auto_update,
            parent=self,
        )

        self.channel_selector = ComboBoxSettingCard(
            cfg.resource_update_channel,
            FIF.UPDATE,
            QCoreApplication.translate(
                "SettingInterface", "select update channel for resource"
            ),
            QCoreApplication.translate(
                "SettingInterface", "select the update channel for the resource"
            ),
            texts=["Alpha", "Beta", "Stable"],
            parent=self,
        )

        self.force_github = SwitchSettingCard(
            FIF.UPDATE,
            QCoreApplication.translate("SettingInterface", "Force use GitHub"),
            QCoreApplication.translate(
                "SettingInterface",
                "Skip MirrorChyan for all update checks and downloads.",
            ),
            configItem=cfg.force_github,
            parent=self,
        )

        self.reset_resource_card = PrimaryPushSettingCard(
            text=QCoreApplication.translate("SettingInterface", "Reset"),
            icon=FIF.SYNC,
            title=QCoreApplication.translate("SettingInterface", "Reset resource"),
            content=QCoreApplication.translate(
                "SettingInterface",
                "Download the full package again, even if the current version is up to date.",
            ),
            parent=self,
        )

        self.github_api_key_card = LineEditCard(
            FIF.LINK,
            QCoreApplication.translate("SettingInterface", "GitHub API Key"),
            content=QCoreApplication.translate(
                "SettingInterface",
                "Personal access tokens increase GitHub API rate limits for update checks.",
            ),
            parent=self,
            is_passwork=True,
            num_only=False,
        )
        self.github_api_key_card.lineEdit.setPlaceholderText(
            QCoreApplication.translate(
                "SettingInterface", "Optional token for authenticated GitHub requests"
            )
        )
        self.github_api_key_card.lineEdit.setText(self._get_github_api_key_text())
        self.github_api_key_card.lineEdit.textChanged.connect(
            self._on_github_api_key_change
        )

        self.proxy = ProxySettingCard(
            FIF.GLOBE,
            QCoreApplication.translate("SettingInterface", "Use Proxy"),
            QCoreApplication.translate(
                "SettingInterface",
                "After filling in the proxy settings, all traffic except that to the Mirror will be proxied.",
            ),
            parent=self,
        )

        self._initialize_proxy_controls()
        self.MirrorCard.lineEdit.textChanged.connect(self._onMirrorCardChange)
        self.reset_resource_card.clicked.connect(reset)

        self.addSettingCard(self.MirrorCard)
        self.addSettingCard(self.auto_update)
        self.addSettingCard(self.channel_selector)
        self.addSettingCard(self.force_github)
        self.addSettingCard(self.reset_resource_card)
        self.addSettingCard(self.github_api_key_card)
        self.addSettingCard(self.proxy)

        self._updates.cdk_changed.connect(self._configure_mirror_card)
        cfg.force_github.valueChanged.connect(self._configure_mirror_card)
        services.view_signals.config_changed.connect(self.refresh)
        services.view_signals.resources_enabled.connect(self.refresh)
        self.refresh()

    def refresh(self):
        self.interface_data = self._service_coordinator.tasks.interface
        self.reset_resource_card.setEnabled(not cfg.get(cfg.multi_resource_adaptation))
        self._configure_mirror_card()
        self._apply_resource_auto_update_policy()

    def _initialize_proxy_controls(self):
        self.proxy.combobox.setCurrentIndex(cfg.get(cfg.proxy))
        self._show_proxy()
        self.proxy.combobox.currentIndexChanged.connect(self._select_proxy)
        self.proxy.input.textChanged.connect(self._edit_proxy)

    def _proxy_item(self):
        return (
            cfg.http_proxy
            if self.proxy.combobox.currentIndex() == 0
            else cfg.socks5_proxy
        )

    def _show_proxy(self):
        with QSignalBlocker(self.proxy.input):
            self.proxy.input.setText(cfg.get(self._proxy_item()))

    def _select_proxy(self, index):
        cfg.set(cfg.proxy, index)
        self._show_proxy()

    def _edit_proxy(self, value):
        cfg.set(self._proxy_item(), value)

    def _configure_mirror_card(self):
        metadata = self.interface_data or {}
        rid = metadata.get("mirrorchyan_rid")
        rid = rid.strip() if isinstance(rid, str) else ""
        if cfg.get(cfg.multi_resource_adaptation) and not rid:
            rid = "MFW-PyQt6"
        forced = cfg.get(cfg.force_github)
        enabled = bool(rid) and not forced
        card = self.MirrorCard
        card.lineEdit.setEnabled(enabled)
        card.bodyLabel.setVisible(enabled)
        if not enabled:
            self._loaded_revision = None
            with QSignalBlocker(card.lineEdit):
                card.lineEdit.clear()
            card.setContent(
                QCoreApplication.translate(
                    "SettingInterface",
                    "MirrorChyan is disabled while GitHub is forced.",
                )
                if forced
                else QCoreApplication.translate(
                    "SettingInterface",
                    "Resource does not support Mirrorchyan, right-click about mirror to unlock input",
                )
            )
            return
        if self._loaded_revision != self._updates.revision:
            self._loaded_revision = self._updates.revision
            with QSignalBlocker(card.lineEdit):
                value = self._get_mirror_holder_text()
                if value != card.lineEdit.text():
                    card.lineEdit.setText(value)
        card.setContent(
            QCoreApplication.translate(
                "SettingInterface",
                "Optional. Use MirrorChyan for downloads and check CDK status when checking for updates.",
            )
        )
        status = self._updates.cdk(rid)
        expiry = cfg.get(cfg.cdk_expired_time) if card.lineEdit.text() else None
        card.show_status(status, expiry)

    def _get_mirror_holder_text(self) -> str:
        encrypted = cfg.get(cfg.Mcdk)
        if not encrypted:
            return ""
        try:
            decrypted = crypto_manager.decrypt_payload(encrypted)
            # 确保返回的是字符串
            if isinstance(decrypted, (bytes, bytearray)):
                return decrypted.decode("utf-8", errors="ignore")
            elif isinstance(decrypted, memoryview):
                return bytes(decrypted).decode("utf-8", errors="ignore")
            return str(decrypted)
        except (OSError, ValueError, TypeError, InvalidToken):
            logger.warning("解密 Mirror CDK 失败")
            signalBus.info_bar_requested.emit(
                "warning",
                QCoreApplication.translate(
                    "SettingInterface",
                    "decrypt Mirror CDK failed, please fill in again and save.",
                ),
            )
            return ""

    def _onMirrorCardChange(self):
        edit = self.MirrorCard.lineEdit
        value = edit.text().strip()
        if edit.text() != value:
            with QSignalBlocker(edit):
                edit.setText(value)
        try:
            cfg.set(cfg.Mcdk, crypto_manager.encrypt_text(value) if value else "")
        except (OSError, ValueError, TypeError, InvalidToken) as exc:
            logger.error("保存 Mirror CDK 失败")
            signalBus.info_bar_requested.emit(
                "error",
                QCoreApplication.translate(
                    "SettingInterface", "Failed to save Mirror CDK: {}"
                ).format(type(exc).__name__),
            )

    def _get_github_api_key_text(self) -> str:
        """读取 GitHub 令牌，兼容历史明文并在可行时迁移为密文。"""
        stored_value = cfg.get(cfg.github_api_key) or ""
        if not stored_value:
            return ""

        try:
            token_text = crypto_manager.decrypt_text(
                stored_value,
                fallback_to_plaintext=True,
            ).strip()
        except (OSError, ValueError, TypeError, InvalidToken):
            logger.warning("读取 GitHub API Key 失败")
            signalBus.info_bar_requested.emit(
                "warning",
                QCoreApplication.translate(
                    "SettingInterface",
                    "Failed to read GitHub token, please save it again.",
                ),
            )
            return ""

        if token_text and not crypto_manager.is_encrypted_text(stored_value):
            try:
                cfg.set(cfg.github_api_key, crypto_manager.encrypt_text(token_text))
                logger.info("检测到旧版明文 GitHub API Key，已自动迁移为加密存储")
            except (OSError, ValueError, TypeError, InvalidToken) as exc:
                logger.warning("迁移 GitHub API Key 到加密存储失败: %s", exc)

        return token_text

    def _on_github_api_key_change(self, text: str):
        token_text = str(text).strip()
        if not token_text:
            cfg.set(cfg.github_api_key, "")
            return

        try:
            cfg.set(cfg.github_api_key, crypto_manager.encrypt_text(token_text))
        except (OSError, ValueError, TypeError, InvalidToken) as exc:
            logger.error("加密 GitHub API Key 失败")
            signalBus.info_bar_requested.emit(
                "error",
                QCoreApplication.translate(
                    "SettingInterface", "Failed to save GitHub token: {}."
                ).format(type(exc).__name__),
            )

    def _apply_resource_auto_update_policy(self) -> None:
        """ci/alpha 资源版本禁用自动更新开关，仅保留手动更新。"""
        from app.utils.version_policy import version_disallows_auto_update

        version = str(self.interface_data.get("version", "") or "")
        disabled = version_disallows_auto_update(version)
        self.auto_update.setEnabled(not disabled)
        self.auto_update.switchButton.setEnabled(not disabled)
        self.auto_update.setContent(
            QCoreApplication.translate(
                "SettingInterface",
                "Auto update is disabled for CI/Alpha resource versions. "
                "Please update manually.",
            )
            if disabled
            else QCoreApplication.translate(
                "SettingInterface",
                "Automatically download and apply updates once available",
            )
        )
