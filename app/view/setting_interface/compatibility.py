from PySide6.QtCore import QCoreApplication, QSignalBlocker, QTimer
from PySide6.QtWidgets import QDialog
from qfluentwidgets import (
    BodyLabel,
    SettingCardGroup,
    SwitchSettingCard,
)
from qfluentwidgets import FluentIcon as FIF

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.view.setting_interface.widget.slider_setting_card import SliderSettingCard
from app.widget.dialogs import MessageBoxBase


class CompatibilitySettings(SettingCardGroup):
    def __init__(self, services, parent=None):
        super().__init__(
            QCoreApplication.translate(
                "SettingInterface", "Experimental / Compatibility"
            ),
            parent,
        )
        self._service_coordinator = services
        self.multi_instance_card = SwitchSettingCard(
            FIF.SETTING,
            QCoreApplication.translate("SettingInterface", "Multi-instance"),
            QCoreApplication.translate(
                "SettingInterface",
                "Allow switching configurations while tasks are running so multiple configurations can run at the same time.",
            ),
            parent=self,
        )
        self.multi_resource_adaptation_card = SwitchSettingCard(
            FIF.SETTING,
            QCoreApplication.translate("SettingInterface", "Multi-resource adaptation"),
            QCoreApplication.translate(
                "SettingInterface",
                "Experimental. Enable loading multiple resource bundles; may impact stability.",
            ),
            parent=self,
        )

        self.save_screenshot_card = SwitchSettingCard(
            FIF.SAVE_AS,
            QCoreApplication.translate("SettingInterface", "Save screenshot"),
            QCoreApplication.translate(
                "SettingInterface", "Save a screenshot when experimental features run"
            ),
            cfg.save_screenshot,
            self,
        )

        # 初始化时计算描述（按每张图片200KB计算）
        initial_content = self._cache_size(cfg.get(cfg.log_max_images))
        self.log_max_images_card = SliderSettingCard(
            FIF.PHOTO,
            QCoreApplication.translate("SettingInterface", "Max log images"),
            initial_content,
            parent=self,
            minimum=1,
            maximum=300,
            step=1,
            config_item=cfg.log_max_images,
            on_value_changed=self._on_log_max_images_changed,
        )

        self.addSettingCard(self.multi_instance_card)
        self.addSettingCard(self.multi_resource_adaptation_card)
        self.addSettingCard(self.save_screenshot_card)
        self.addSettingCard(self.log_max_images_card)

        services.view_signals.runtime_state_changed.connect(self._render_modes)
        services.view_signals.mode_changed.connect(self._render_modes)
        services.view_signals.resources_enabled.connect(self._render_modes)
        self._render_modes()
        self.multi_instance_card.checkedChanged.connect(self._on_multi_instance_changed)
        self.multi_resource_adaptation_card.checkedChanged.connect(
            self._on_multi_resource_adaptation_changed
        )

    def _confirm_enable_multi_resource(self) -> bool:
        """开启多资源适配前进行二次确认"""
        confirm_dialog = MessageBoxBase(self.window())
        confirm_dialog.widget.setMinimumWidth(420)
        confirm_dialog.widget.setMinimumHeight(200)

        title = BodyLabel(
            QCoreApplication.translate(
                "SettingInterface", "Enable multi-resource adaptation?"
            ),
            confirm_dialog,
        )
        title.setStyleSheet("font-weight: 600;")
        desc = BodyLabel(
            QCoreApplication.translate(
                "SettingInterface",
                "After enabling the multi-configuration feature, the resource "
                "directories will be reconfigured. This operation is irreversible; "
                "please proceed with caution.",
            ),
            confirm_dialog,
        )
        desc.setWordWrap(True)

        confirm_dialog.viewLayout.addWidget(title)
        confirm_dialog.viewLayout.addSpacing(6)
        confirm_dialog.viewLayout.addWidget(desc)

        wait_seconds = 5
        base_yes_text = QCoreApplication.translate("SettingInterface", "Enable")
        confirm_dialog.yesButton.setText(f"{base_yes_text} ({wait_seconds}s)")
        confirm_dialog.cancelButton.setText(
            QCoreApplication.translate("SettingInterface", "Cancel")
        )

        # 在 5 秒倒计时结束前禁用确认按钮，防止误触
        confirm_dialog.yesButton.setEnabled(False)

        def _unlock_yes_button(remaining: int):
            # 对话框已关闭则不再更新
            if not confirm_dialog.isVisible():
                return

            if remaining > 0:
                confirm_dialog.yesButton.setText(f"{base_yes_text} ({remaining}s)")
                QTimer.singleShot(
                    1000, confirm_dialog, lambda: _unlock_yes_button(remaining - 1)
                )
            else:
                confirm_dialog.yesButton.setText(base_yes_text)
                confirm_dialog.yesButton.setEnabled(True)

        QTimer.singleShot(
            1000, confirm_dialog, lambda: _unlock_yes_button(wait_seconds - 1)
        )

        try:
            return confirm_dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            confirm_dialog.deleteLater()

    def _render_modes(self, *_):
        available = self._service_coordinator.runtime.can_change_modes()
        enabled = bool(cfg.get(cfg.multi_resource_adaptation))
        for card, item, allowed in (
            (self.multi_instance_card, cfg.multi_instance_enabled, available),
            (
                self.multi_resource_adaptation_card,
                cfg.multi_resource_adaptation,
                available and not enabled,
            ),
        ):
            with QSignalBlocker(card):
                card.setChecked(bool(cfg.get(item)))
            card.setEnabled(allowed)
            card.setToolTip(
                ""
                if available
                else QCoreApplication.translate(
                    "SettingInterface", "Please stop all tasks first."
                )
            )

    def _mode_busy(self):
        signalBus.info_bar_requested.emit(
            "warning",
            QCoreApplication.translate(
                "SettingInterface", "Please stop all tasks first."
            ),
        )

    def _on_multi_instance_changed(self, checked):
        if not self._service_coordinator.runtime.set_multi_instance(checked):
            self._mode_busy()
        self._render_modes()

    def _on_multi_resource_adaptation_changed(self, checked: bool):
        # Restore the saved state while waiting for a decision in a nested Qt loop.
        self._render_modes()
        if not checked or cfg.get(cfg.multi_resource_adaptation):
            return
        runtime = self._service_coordinator.runtime
        if not runtime.can_change_modes():
            self._mode_busy()
            return
        if not self._confirm_enable_multi_resource():
            return
        if not runtime.can_change_modes():
            self._mode_busy()
        else:
            self._service_coordinator.enable_multi_resource()
        self._render_modes()

    def _cache_size(self, count):
        size = count * 200
        usage = f"{size} KB" if size < 1024 else f"{size / 1024:.2f} MB"
        return QCoreApplication.translate(
            "SettingInterface", "Set cache image count, current cache usage: {}"
        ).format(usage)

    def _on_log_max_images_changed(self, value: int):
        self.log_max_images_card.setContent(self._cache_size(value))
