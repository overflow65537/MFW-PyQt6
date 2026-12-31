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

        self.MirrorCard = MirrorCdkLineEditCard(
            icon=FIF.APPLICATION,
            title=QCoreApplication.translate("SettingInterface", "mirrorchyan CDK"),
            content=QCoreApplication.translate(
                "SettingInterface", "Enter mirrorchyan CDK for stable update path"
            ),
            holderText=self._get_mirror_holder_text(),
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
                "SettingInterface", "Force use GitHub for resource update"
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
                "Redownload resource package without version/tag check",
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
        """根据接口能力打开/关闭 mirror CDK 文本域。"""
        metadata = self.interface_data or {}
        mirror_supported = bool(metadata.get("mirrorchyan_rid"))
        if mirror_supported:
            self.MirrorCard.setContent(
                QCoreApplication.translate(
                    "SettingInterface", "Enter mirrorchyan CDK for stable update path"
                )
            )
            self.MirrorCard.lineEdit.setEnabled(True)
        else:
            self.MirrorCard.setContent(
                QCoreApplication.translate(
                    "SettingInterface",
                    "Resource does not support Mirrorchyan, right-click about mirror to unlock input",
                )
            )
            self.MirrorCard.lineEdit.setEnabled(False)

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
        except (OSError, ValueError, TypeError, InvalidToken) as exc:
            logger.warning("解密 Mirror CDK 失败: %s", exc)
            signalBus.info_bar_requested.emit(
                "warning",
                QCoreApplication.translate(
                    "SettingInterface",
                    "decrypt Mirror CDK failed, please fill in again and save.",
                ),
            )
            return ""

    def _onMirrorCardChange(self):
        """处理 Mirror CDK 输入变化，检查并删除行尾空格后保存。"""
        current_text = self.MirrorCard.lineEdit.text()

        # 检查行尾是否有空格，如果有则删除
        if current_text and current_text.rstrip() != current_text:
            # 删除行尾空格
            cleaned_text = current_text.rstrip()
            # 更新输入框内容（不触发信号，避免循环）
            self.MirrorCard.lineEdit.blockSignals(True)
            self.MirrorCard.lineEdit.setText(cleaned_text)
            self.MirrorCard.lineEdit.blockSignals(False)
            current_text = cleaned_text

        # 保存配置
        try:
            encrypted = crypto_manager.encrypt_payload(current_text)
            encrypted_value = (
                encrypted.decode("utf-8", errors="ignore")
                if isinstance(encrypted, bytes)
                else str(encrypted)
            )
            cfg.set(cfg.Mcdk, encrypted_value)
            logger.info("Mirror CDK 已保存")
        except (OSError, ValueError, TypeError, InvalidToken) as exc:
            logger.error("加密 Mirror CDK 失败: %s", exc)
            signalBus.info_bar_requested.emit(
                "error",
                QCoreApplication.translate(
                    "SettingInterface", "Failed to save Mirror CDK: {}"
                ).format(str(exc)),
            )
            return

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
        except (OSError, ValueError, TypeError, InvalidToken) as exc:
            logger.warning("读取 GitHub API Key 失败: %s", exc)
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
            logger.error("加密 GitHub API Key 失败: %s", exc)
            signalBus.info_bar_requested.emit(
                "error",
                QCoreApplication.translate(
                    "SettingInterface", "Failed to save GitHub token: {}."
                ).format(str(exc)),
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
