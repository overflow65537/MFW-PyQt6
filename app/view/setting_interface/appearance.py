from pathlib import Path

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QFileDialog
from qfluentwidgets import (
    ComboBoxSettingCard,
    CustomColorSettingCard,
    OptionsSettingCard,
    SettingCardGroup,
    SwitchSettingCard,
    ToolButton,
    setTheme,
    setThemeColor,
)
from qfluentwidgets import FluentIcon as FIF

from app.common.config import cfg, isWin11
from app.common.fluent_tooltip import apply_fluent_tooltip
from app.common.signal_bus import signalBus
from app.view.setting_interface.widget.line_edit_card import LineEditCard
from app.view.setting_interface.widget.slider_setting_card import SliderSettingCard


class AppearanceSettings(SettingCardGroup):
    def __init__(self, parent=None):
        super().__init__(
            QCoreApplication.translate("SettingInterface", "Personalization"), parent
        )

        self.micaCard = SwitchSettingCard(
            FIF.TRANSPARENT,
            QCoreApplication.translate("SettingInterface", "Mica Effect"),
            QCoreApplication.translate(
                "SettingInterface", "Apply semi transparent to windows and surfaces"
            ),
            cfg.micaEnabled,
            self,
        )
        self.themeCard = OptionsSettingCard(
            cfg.themeMode,
            FIF.BRUSH,
            QCoreApplication.translate("SettingInterface", "Application Theme"),
            QCoreApplication.translate(
                "SettingInterface", "Change the appearance of your application"
            ),
            texts=[
                QCoreApplication.translate("SettingInterface", "Light"),
                QCoreApplication.translate("SettingInterface", "Dark"),
                QCoreApplication.translate("SettingInterface", "Use system setting"),
            ],
            parent=self,
        )
        self.themeColorCard = CustomColorSettingCard(
            cfg.themeColor,
            FIF.PALETTE,
            QCoreApplication.translate("SettingInterface", "Theme Color"),
            QCoreApplication.translate(
                "SettingInterface", "Change the theme color of your application"
            ),
            self,
        )
        self.zoomCard = OptionsSettingCard(
            cfg.dpiScale,
            FIF.ZOOM,
            QCoreApplication.translate("SettingInterface", "Interface Zoom"),
            QCoreApplication.translate(
                "SettingInterface", "Change the size of widgets and fonts"
            ),
            texts=[
                "100%",
                "125%",
                "150%",
                "175%",
                "200%",
                QCoreApplication.translate("SettingInterface", "Use system setting"),
            ],
            parent=self,
        )
        self.languageCard = ComboBoxSettingCard(
            cfg.language,
            FIF.LANGUAGE,
            QCoreApplication.translate("SettingInterface", "Language"),
            QCoreApplication.translate(
                "SettingInterface", "Set your preferred language for UI"
            ),
            texts=["简体中文", "繁體中文", "日本語", "English"],
            parent=self,
        )

        self.remember_geometry_card = SwitchSettingCard(
            FIF.PIN,
            QCoreApplication.translate("SettingInterface", "Restore window position"),
            QCoreApplication.translate(
                "SettingInterface",
                "When enabled, the application reopens at the last recorded size and position",
            ),
            cfg.remember_window_geometry,
            self,
        )
        self.advanced_settings_card = SwitchSettingCard(
            FIF.SETTING,
            QCoreApplication.translate("SettingInterface", "Advanced Settings"),
            QCoreApplication.translate(
                "SettingInterface", "Enable to show more options in Pre-configuration"
            ),
            cfg.show_advanced_startup_options,
            self,
        )

        background_path_value = cfg.get(cfg.background_image_path) or ""
        self.background_image_card = LineEditCard(
            FIF.PHOTO,
            QCoreApplication.translate("SettingInterface", "Background Image"),
            holderText=background_path_value,
            content=QCoreApplication.translate(
                "SettingInterface", "Select an image as application background"
            ),
            parent=self,
            num_only=False,
            button=True,
        )
        self.background_image_card.lineEdit.setPlaceholderText(
            QCoreApplication.translate(
                "SettingInterface", "Choose an image file (png/jpg/webp/bmp)"
            )
        )
        self.background_image_card.lineEdit.setText(background_path_value)
        self.background_image_card.lineEdit.setClearButtonEnabled(True)
        apply_fluent_tooltip(self.background_image_card.lineEdit, background_path_value)
        apply_fluent_tooltip(
            self.background_image_card.toolbutton,
            QCoreApplication.translate("SettingInterface", "Browse image file"),
        )
        self.background_image_card.toolbutton.clicked.connect(
            self._choose_background_image
        )
        self.background_image_card.lineEdit.editingFinished.connect(
            self._on_background_path_editing_finished
        )

        self.background_image_clear_button = ToolButton(
            FIF.DELETE, self.background_image_card
        )
        apply_fluent_tooltip(
            self.background_image_clear_button,
            QCoreApplication.translate("SettingInterface", "Clear background image"),
        )
        self.background_image_clear_button.clicked.connect(self._clear_background_image)
        clear_insert_index = self.background_image_card.hBoxLayout.count() - 1
        self.background_image_card.hBoxLayout.insertSpacing(clear_insert_index, 8)
        self.background_image_card.hBoxLayout.insertWidget(
            clear_insert_index + 1, self.background_image_clear_button, 0
        )

        home_cover_path_value = cfg.get(cfg.home_cover_image_path) or ""
        self.home_cover_image_card = LineEditCard(
            FIF.PHOTO,
            QCoreApplication.translate("SettingInterface", "Home Cover Image"),
            holderText=home_cover_path_value,
            content=QCoreApplication.translate(
                "SettingInterface", "Select an image as Home hero cover"
            ),
            parent=self,
            num_only=False,
            button=True,
        )
        self.home_cover_image_card.lineEdit.setPlaceholderText(
            QCoreApplication.translate(
                "SettingInterface", "Choose an image file (png/jpg/webp/bmp)"
            )
        )
        self.home_cover_image_card.lineEdit.setText(home_cover_path_value)
        self.home_cover_image_card.lineEdit.setClearButtonEnabled(True)
        apply_fluent_tooltip(self.home_cover_image_card.lineEdit, home_cover_path_value)
        apply_fluent_tooltip(
            self.home_cover_image_card.toolbutton,
            QCoreApplication.translate("SettingInterface", "Browse image file"),
        )
        self.home_cover_image_card.toolbutton.clicked.connect(
            self._choose_home_cover_image
        )
        self.home_cover_image_card.lineEdit.editingFinished.connect(
            self._on_home_cover_path_editing_finished
        )

        self.home_cover_image_clear_button = ToolButton(
            FIF.DELETE, self.home_cover_image_card
        )
        apply_fluent_tooltip(
            self.home_cover_image_clear_button,
            QCoreApplication.translate("SettingInterface", "Clear home cover image"),
        )
        self.home_cover_image_clear_button.clicked.connect(self._clear_home_cover_image)
        home_clear_insert_index = self.home_cover_image_card.hBoxLayout.count() - 1
        self.home_cover_image_card.hBoxLayout.insertSpacing(home_clear_insert_index, 8)
        self.home_cover_image_card.hBoxLayout.insertWidget(
            home_clear_insert_index + 1, self.home_cover_image_clear_button, 0
        )

        self.background_opacity_card = SliderSettingCard(
            FIF.TRANSPARENT,
            QCoreApplication.translate("SettingInterface", "Background Opacity"),
            QCoreApplication.translate(
                "SettingInterface", "Adjust transparency of the background image"
            ),
            parent=self,
            minimum=0,
            maximum=100,
            step=5,
            suffix="%",
            config_item=cfg.background_image_opacity,
            on_value_changed=self._on_background_opacity_changed,
        )

        self.addSettingCard(self.micaCard)
        self.addSettingCard(self.themeCard)
        self.addSettingCard(self.themeColorCard)
        self.addSettingCard(self.background_image_card)
        self.addSettingCard(self.home_cover_image_card)
        self.addSettingCard(self.background_opacity_card)
        self.addSettingCard(self.zoomCard)
        self.addSettingCard(self.languageCard)
        self.addSettingCard(self.remember_geometry_card)
        self.addSettingCard(self.advanced_settings_card)

        self.micaCard.setEnabled(isWin11())
        self.micaCard.checkedChanged.connect(signalBus.micaEnableChanged)
        cfg.themeChanged.connect(self._apply_theme)
        self.themeColorCard.colorChanged.connect(setThemeColor)

    def _apply_theme(self, theme):
        setTheme(theme)

    def _choose_background_image(self):
        """弹出文件选择器选择背景图。"""
        path, _ = QFileDialog.getOpenFileName(
            self,
            QCoreApplication.translate("SettingInterface", "Select background image"),
            str(Path.home()),
            QCoreApplication.translate(
                "SettingInterface", "Images (*.png *.jpg *.jpeg *.bmp *.webp)"
            ),
        )
        if not path:
            return
        self._update_background_image(path)

    def _clear_background_image(self):
        """清除当前背景图配置并同步到主界面。"""
        if not hasattr(self, "background_image_card"):
            return
        self._update_background_image("")

    def _choose_home_cover_image(self):
        """弹出文件选择器选择首页封面图。"""
        path, _ = QFileDialog.getOpenFileName(
            self,
            QCoreApplication.translate("SettingInterface", "Select home cover image"),
            str(Path.home()),
            QCoreApplication.translate(
                "SettingInterface", "Images (*.png *.jpg *.jpeg *.bmp *.webp)"
            ),
        )
        if not path:
            return
        self._update_home_cover_image(path)

    def _clear_home_cover_image(self):
        """清除首页封面图配置。"""
        if not hasattr(self, "home_cover_image_card"):
            return
        self._update_home_cover_image("")

    def _on_background_path_editing_finished(self):
        """手动输入背景图路径后校验并应用。"""
        if not hasattr(self, "background_image_card"):
            return
        path = self.background_image_card.lineEdit.text().strip()
        if not path:
            self._update_background_image("")
            return
        self._update_background_image(path, notify_missing=True)

    def _on_home_cover_path_editing_finished(self):
        """手动输入首页封面路径后校验并应用。"""
        if not hasattr(self, "home_cover_image_card"):
            return
        path = self.home_cover_image_card.lineEdit.text().strip()
        if not path:
            self._update_home_cover_image("")
            return
        self._update_home_cover_image(path, notify_missing=True)

    def _update_background_image(self, path: str, notify_missing: bool = False):
        """更新配置中的背景图路径并通知主窗口。"""
        normalized = str(Path(path).expanduser()) if path else ""
        if normalized and not Path(normalized).is_file():
            if notify_missing:
                signalBus.info_bar_requested.emit(
                    "warning",
                    QCoreApplication.translate(
                        "SettingInterface", "Image file does not exist"
                    ),
                )
            # 回滚到上一次有效的路径
            previous = cfg.get(cfg.background_image_path) or ""
            self.background_image_card.lineEdit.setText(previous)
            self.background_image_card.lineEdit.setToolTip(previous)
            return

        cfg.set(cfg.background_image_path, normalized)
        self.background_image_card.lineEdit.setText(normalized)
        self.background_image_card.lineEdit.setToolTip(normalized)
        signalBus.background_image_changed.emit(normalized)

    def _update_home_cover_image(self, path: str, notify_missing: bool = False):
        """更新配置中的首页封面图路径并通知首页。"""
        normalized = str(Path(path).expanduser()) if path else ""
        if normalized and not Path(normalized).is_file():
            if notify_missing:
                signalBus.info_bar_requested.emit(
                    "warning",
                    QCoreApplication.translate(
                        "SettingInterface", "Image file does not exist"
                    ),
                )
            previous = cfg.get(cfg.home_cover_image_path) or ""
            self.home_cover_image_card.lineEdit.setText(previous)
            self.home_cover_image_card.lineEdit.setToolTip(previous)
            return

        cfg.set(cfg.home_cover_image_path, normalized)
        self.home_cover_image_card.lineEdit.setText(normalized)
        self.home_cover_image_card.lineEdit.setToolTip(normalized)
        signalBus.home_cover_image_changed.emit(normalized)

    def _on_background_opacity_changed(self, value: int):
        """调整背景透明度并实时应用。"""
        try:
            value_int = int(value)
        except (TypeError, ValueError):
            value_int = 80
        value_int = max(0, min(100, value_int))
        signalBus.background_opacity_changed.emit(value_int)
