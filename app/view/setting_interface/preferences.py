import sys

from PySide6.QtCore import QCoreApplication
from qfluentwidgets import (
    ComboBoxSettingCard,
    PrimaryPushSettingCard,
    SettingCardGroup,
    SwitchSettingCard,
)
from qfluentwidgets import FluentIcon as FIF

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.view.setting_interface.widget.line_edit_card import LineEditCard
from app.view.setting_interface.widget.slider_setting_card import SliderSettingCard


class StartupSettings(SettingCardGroup):
    def __init__(self, parent=None):
        super().__init__(
            QCoreApplication.translate("SettingInterface", "Custom Startup"), parent
        )
        self.run_after_startup = SwitchSettingCard(
            FIF.SPEED_HIGH,
            QCoreApplication.translate("SettingInterface", "run after startup"),
            QCoreApplication.translate(
                "SettingInterface",
                "Launch the task immediately after starting the GUI program",
            ),
            configItem=cfg.run_after_startup,
            parent=self,
        )
        self.auto_minimize_card = SwitchSettingCard(
            FIF.MINIMIZE,
            QCoreApplication.translate("SettingInterface", "Start minimized"),
            QCoreApplication.translate(
                "SettingInterface",
                "Automatically minimize the window right after launch",
            ),
            configItem=cfg.auto_minimize_on_startup,
            parent=self,
        )
        self.minimize_to_tray_card = SwitchSettingCard(
            FIF.MINIMIZE,
            QCoreApplication.translate(
                "SettingInterface", "Minimize to tray (Windows)"
            ),
            QCoreApplication.translate(
                "SettingInterface",
                "When enabled, minimizing the window will hide it to the system tray",
            ),
            configItem=cfg.minimize_to_tray_on_minimize_windows,
            parent=self,
        )
        if not sys.platform.startswith("win32"):
            # Windows 专属功能：其它平台禁用
            self.minimize_to_tray_card.setEnabled(False)
        self.startup_page_card = ComboBoxSettingCard(
            cfg.startup_page,
            FIF.HOME,
            QCoreApplication.translate("SettingInterface", "Initial Page"),
            QCoreApplication.translate(
                "SettingInterface", "Choose which page to show after launch"
            ),
            texts=[
                QCoreApplication.translate("SettingInterface", "Last visited"),
                QCoreApplication.translate("SettingInterface", "Home"),
                QCoreApplication.translate("SettingInterface", "Task"),
                QCoreApplication.translate("SettingInterface", "Monitor"),
                QCoreApplication.translate("SettingInterface", "Schedule"),
                QCoreApplication.translate("SettingInterface", "Setting"),
            ],
            parent=self,
        )
        self.addSettingCard(self.run_after_startup)
        self.addSettingCard(self.auto_minimize_card)
        self.addSettingCard(self.minimize_to_tray_card)
        self.addSettingCard(self.startup_page_card)


class PrivacySettings(SettingCardGroup):
    def __init__(self, services, parent=None):
        super().__init__(
            QCoreApplication.translate("SettingInterface", "Privacy"), parent
        )
        self._service_coordinator = services
        enabled, description = self._telemetry_policy()
        self.telemetry_card = SwitchSettingCard(
            FIF.INFO,
            QCoreApplication.translate("SettingInterface", "Help improve software"),
            description,
            configItem=cfg.telemetry_enabled,
            parent=self,
        )
        self.telemetry_card.setEnabled(enabled)
        self.addSettingCard(self.telemetry_card)
        services.view_signals.config_changed.connect(self.refresh)

    def refresh(self):
        enabled, description = self._telemetry_policy()
        self.telemetry_card.setEnabled(enabled)
        self.telemetry_card.setContent(description)

    def _telemetry_policy(self) -> tuple[bool, str]:
        if self._service_coordinator.is_telemetry_forced_disabled():
            return False, QCoreApplication.translate(
                "SettingInterface", "Telemetry is disabled in development builds."
            )
        return True, QCoreApplication.translate(
            "SettingInterface",
            "Allow anonymous crash and task statistics to be sent to the "
            "resource author's Sentry project.",
        )


class TaskSettings(SettingCardGroup):
    def __init__(self, parent=None):
        super().__init__(
            QCoreApplication.translate("SettingInterface", "Task Settings"), parent
        )

        self.monitor_auto_card = SwitchSettingCard(
            FIF.CAMERA,
            QCoreApplication.translate(
                "SettingInterface", "Start monitoring automatically"
            ),
            QCoreApplication.translate(
                "SettingInterface",
                "Show a live preview after a task connects to the device.",
            ),
            configItem=cfg.monitor_auto_start,
            parent=self,
        )
        self.addSettingCard(self.monitor_auto_card)

        self.monitor_capture_fps_card = SliderSettingCard(
            FIF.CAMERA,
            QCoreApplication.translate("SettingInterface", "Monitor capture rate"),
            QCoreApplication.translate(
                "SettingInterface",
                "Preview frames per second shared by all views of this device.",
            ),
            parent=self,
            minimum=1,
            maximum=120,
            step=1,
            suffix=" FPS",
            config_item=cfg.monitor_capture_fps,
        )

        self.addSettingCard(self.monitor_capture_fps_card)

        self.monitor_recognition_roi_card = SwitchSettingCard(
            FIF.SEARCH,
            QCoreApplication.translate("SettingInterface", "Recognition ROI overlay"),
            QCoreApplication.translate(
                "SettingInterface",
                "Draw recognition hit boxes on the monitoring preview during tasks. "
                "This feature consumes significant system resources.",
            ),
            configItem=cfg.monitor_recognition_roi_enabled,
            parent=self,
        )
        self.addSettingCard(self.monitor_recognition_roi_card)

        self.gpu_acceleration_card = SwitchSettingCard(
            FIF.SPEED_HIGH,
            QCoreApplication.translate("SettingInterface", "GPU Acceleration"),
            QCoreApplication.translate(
                "SettingInterface",
                "Enable GPU hardware acceleration for resource inference",
            ),
            configItem=cfg.enable_gpu_acceleration,
            parent=self,
        )

        self.addSettingCard(self.gpu_acceleration_card)

        self.reco_image_cache_limit_card = SliderSettingCard(
            FIF.PHOTO,
            QCoreApplication.translate(
                "SettingInterface", "Recognition image cache limit"
            ),
            QCoreApplication.translate(
                "SettingInterface",
                "Per-Tasker byte limit for cached recognition images, in MB "
                "(0 means unlimited). Takes effect on the next task run.",
            ),
            parent=self,
            minimum=0,
            maximum=4096,
            step=64,
            suffix=" MB",
            config_item=cfg.reco_image_cache_limit_mb,
        )

        self.addSettingCard(self.reco_image_cache_limit_card)

        self.wechat_ocr_enabled_card = SwitchSettingCard(
            FIF.SEARCH,
            QCoreApplication.translate("SettingInterface", "Enable WeChatOCR"),
            QCoreApplication.translate(
                "SettingInterface",
                "Use the optional WeChatOCR engine for recognition. Requires the "
                "WeChatOCR SDK (Windows x64 / Linux x64); usually slower than PPOCR.",
            ),
            configItem=cfg.wechat_ocr_enabled,
            parent=self,
        )

        self.addSettingCard(self.wechat_ocr_enabled_card)

        self.wechat_ocr_config_card = LineEditCard(
            FIF.EDIT,
            QCoreApplication.translate("SettingInterface", "WeChatOCR config (JSON)"),
            content=QCoreApplication.translate(
                "SettingInterface",
                "Optional JSON object passed to configure_wechat_ocr; "
                "leave empty for auto discovery.",
            ),
            parent=self,
            num_only=False,
        )
        self.wechat_ocr_config_card.lineEdit.setPlaceholderText(
            QCoreApplication.translate(
                "SettingInterface", 'Optional JSON object, e.g. {"model_dir": "..."}'
            )
        )
        self.wechat_ocr_config_card.lineEdit.setText(
            str(cfg.get(cfg.wechat_ocr_config) or "")
        )
        self.wechat_ocr_config_card.lineEdit.setClearButtonEnabled(True)
        self.wechat_ocr_config_card.lineEdit.editingFinished.connect(
            self._on_wechat_ocr_config_edited
        )

        self.addSettingCard(self.wechat_ocr_config_card)

        self.reset_task_layout_card = PrimaryPushSettingCard(
            text=QCoreApplication.translate("SettingInterface", "Reset"),
            icon=FIF.SYNC,
            title=QCoreApplication.translate(
                "SettingInterface", "Reset task page layout"
            ),
            content=QCoreApplication.translate(
                "SettingInterface",
                "Restore the task, option, and log columns to equal width (1:1:1)",
            ),
            parent=self,
        )
        self.reset_task_layout_card.clicked.connect(self._on_reset_task_layout_clicked)
        self.addSettingCard(self.reset_task_layout_card)

    def _on_wechat_ocr_config_edited(self):
        """WeChatOCR 配置 JSON 文本先原样落盘，加载资源时再校验解析。"""
        text = self.wechat_ocr_config_card.lineEdit.text().strip()
        cfg.set(cfg.wechat_ocr_config, text)

    def _on_reset_task_layout_clicked(self):
        """将任务页三栏布局恢复为默认 1:1:1。"""
        signalBus.task_interface_layout_reset_requested.emit()
        signalBus.info_bar_requested.emit(
            "success",
            QCoreApplication.translate(
                "SettingInterface", "Task page layout has been reset"
            ),
        )
