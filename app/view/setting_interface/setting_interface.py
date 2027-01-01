from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import ExpandLayout, ExpandSettingCard, ScrollArea, SettingCard
from qfluentwidgets.common.style_sheet import setCustomStyleSheet

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.desktop.coordinator import ServiceCoordinator
from app.view.setting_interface.appearance import AppearanceSettings
from app.view.setting_interface.compatibility import CompatibilitySettings
from app.view.setting_interface.network import UpdateSettings
from app.view.setting_interface.notifications import NotificationSettings
from app.view.setting_interface.preferences import (
    PrivacySettings,
    StartupSettings,
    TaskSettings,
)
from app.view.setting_interface.shortcuts import ShortcutSettings
from app.view.setting_interface.update_header import UpdateHeader
from app.widget.visual import SECONDARY, TEXT, PanelGroup, paint_title


class _GroupTitles(QObject):
    def eventFilter(self, label, event):
        return event.type() == QEvent.Type.Paint and paint_title(label)


def _card_text(theme):
    return (
        f"SettingCard > QLabel:enabled {{color: {TEXT[theme]}}}"
        f"SettingCard > QLabel#contentLabel:enabled {{color: {SECONDARY[theme]}}}"
    )


class SettingInterface(QWidget):
    """Arrange the independent settings groups in their original scroll order."""

    def __init__(
        self, service_coordinator: ServiceCoordinator, parent=None, *, hotkeys
    ):
        super().__init__(parent)
        self.setObjectName("settingInterface")
        self.groups = QWidget()
        self.group_layout = ExpandLayout(self.groups)
        setCustomStyleSheet(self.groups, _card_text(0), _card_text(1))
        headings = _GroupTitles(self.groups)
        self.scroll_area = ScrollArea(self)
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(24, 24, 24, 0)
        self.main_layout.setSpacing(8)

        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setStyleSheet("background-color: transparent; border: none;")
        self.scroll_area.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )

        self.group_layout.setSpacing(28)
        self.group_layout.setContentsMargins(24, 24, 24, 24)

        self.scroll_content = QWidget()
        self.scroll_content_layout = QVBoxLayout(self.scroll_content)
        self.scroll_content_layout.setContentsMargins(0, 0, 0, 0)
        self.scroll_content_layout.setSpacing(16)

        self.header = UpdateHeader(service_coordinator, self.scroll_content)
        self.scroll_content_layout.addWidget(self.header)
        self.scroll_content_layout.addWidget(self.groups)
        self.scroll_area.setWidget(self.scroll_content)

        self.startup = StartupSettings(self.groups)
        self.tasks = TaskSettings(self.groups)
        self.notifications = NotificationSettings(self.groups)
        self.appearance = AppearanceSettings(self.groups)
        self.privacy = PrivacySettings(service_coordinator, self.groups)
        self.shortcuts = ShortcutSettings(hotkeys, self.groups)
        self.network = UpdateSettings(
            service_coordinator, self.header.reset_resource, self.groups
        )
        self.compatibility = CompatibilitySettings(service_coordinator, self.groups)
        surfaces: dict[QWidget, int] = {self.header: 12}
        for group in (
            self.startup,
            self.tasks,
            self.notifications,
            self.appearance,
            self.privacy,
            self.shortcuts,
            self.network,
            self.compatibility,
        ):
            group.titleLabel.installEventFilter(headings)
            for card in group.children():
                if isinstance(card, (SettingCard, ExpandSettingCard)):
                    surfaces[card] = 6
            self.group_layout.addWidget(group)
        PanelGroup(self, surfaces)
        self.main_layout.addWidget(self.scroll_area, 1)
        self.main_layout.addSpacing(10)
        cfg.appRestartSig.connect(self._restart_tip)
        self._apply_interface_font()

    def _apply_interface_font(self):
        """略微放大设置界面的默认字体以改善可读性。"""
        font = self.font()
        base_size = font.pointSize()
        if base_size <= 0:
            # 如果 pointSize() 返回 -1，说明字体使用像素大小模式
            # 在这种情况下，创建一个新的使用点大小的字体对象
            pixel_size = font.pixelSize()
            if pixel_size > 0:
                # 像素大小转点大小的近似转换（1 点 ≈ 1.33 像素）
                base_size = max(10, int(pixel_size * 0.75))
            else:
                base_size = 10
            # 创建新字体，明确使用点大小模式
            font = QFont(font.family(), base_size + 2)
        else:
            # 字体已使用点大小模式，直接增加点大小
            font.setPointSize(base_size + 2)
        self.setFont(font)

    def _restart_tip(self):
        """显示重启提示。"""
        signalBus.info_bar_requested.emit(
            "info", self.tr("Configuration takes effect after restart")
        )
