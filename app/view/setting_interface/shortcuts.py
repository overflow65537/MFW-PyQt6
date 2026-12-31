from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt
from qfluentwidgets import BodyLabel, SettingCardGroup
from qfluentwidgets import FluentIcon as FIF

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.utils.hotkey_manager import GlobalHotkeyManager
from app.view.setting_interface.widget.line_edit_card import LineEditCard


class ShortcutSettings(SettingCardGroup):
    def __init__(self, hotkeys, parent=None):
        super().__init__(
            QCoreApplication.translate("SettingInterface", "Global Shortcuts"), parent
        )
        self.hotkeys = hotkeys

        start_value = str(cfg.get(cfg.start_task_shortcut) or "")
        stop_value = str(cfg.get(cfg.stop_task_shortcut) or "")

        self.start_shortcut_card = LineEditCard(
            FIF.RIGHT_ARROW,
            QCoreApplication.translate("SettingInterface", "Start task shortcut"),
            holderText=start_value,
            content=QCoreApplication.translate(
                "SettingInterface",
                "Default Ctrl+F1, can also trigger when focus is not on the main window",
            ),
            parent=self,
            num_only=False,
        )
        self._decorate_shortcut_card(
            self.start_shortcut_card,
            QCoreApplication.translate("SettingInterface", "Ctrl+"),
        )
        self._show_key(self.start_shortcut_card, start_value, "ctrl")
        self.start_shortcut_card.lineEdit.setPlaceholderText(
            QCoreApplication.translate(
                "SettingInterface", "Format: Modifier+[Key], e.g. Ctrl+F1"
            )
        )
        self.start_shortcut_card.lineEdit.editingFinished.connect(self._change_start)

        self.stop_shortcut_card = LineEditCard(
            FIF.RIGHT_ARROW,
            QCoreApplication.translate("SettingInterface", "Stop task shortcut"),
            holderText=stop_value,
            content=QCoreApplication.translate(
                "SettingInterface", "Default Alt+F1, used to interrupt tasks in advance"
            ),
            parent=self,
            num_only=False,
        )
        self._decorate_shortcut_card(
            self.stop_shortcut_card,
            QCoreApplication.translate("SettingInterface", "Alt+"),
        )
        self._show_key(self.stop_shortcut_card, stop_value, "alt")
        self.stop_shortcut_card.lineEdit.setPlaceholderText(
            QCoreApplication.translate(
                "SettingInterface", "Format: Modifier+[Key], e.g. Alt+F1"
            )
        )
        self.stop_shortcut_card.lineEdit.editingFinished.connect(self._change_stop)

        self.addSettingCard(self.start_shortcut_card)
        self.addSettingCard(self.stop_shortcut_card)

        if not hotkeys.available:
            message = QCoreApplication.translate(
                "SettingInterface", "Permission denied, shortcuts disabled"
            )
            for card in (self.start_shortcut_card, self.stop_shortcut_card):
                card.setEnabled(False)
                card.setContent(message)
                card.lineEdit.setPlaceholderText(message)

    def _change_start(self):
        self._change(self.start_shortcut_card, "start", cfg.start_task_shortcut, "ctrl")

    def _change_stop(self):
        self._change(self.stop_shortcut_card, "stop", cfg.stop_task_shortcut, "alt")

    def _change(self, card, action, item, modifier):
        key = card.lineEdit.text().strip()
        result = self.hotkeys.change(action, f"{modifier}+{key}") if key else "empty"
        self._show_key(card, cfg.get(item), modifier)
        if result == "saved":
            return
        message = {
            "empty": QCoreApplication.translate(
                "SettingInterface", "Key cannot be empty"
            ),
            "denied": QCoreApplication.translate(
                "SettingInterface", "Permission denied, shortcuts disabled"
            ),
            "invalid": QCoreApplication.translate(
                "SettingInterface",
                "Key format is invalid, restored to previous configuration.",
            ),
            "conflict": QCoreApplication.translate(
                "SettingInterface",
                "Shortcut unavailable or already in use. The previous shortcut was kept.",
            ),
            "failed": QCoreApplication.translate(
                "SettingInterface",
                "Could not save the shortcut. The previous shortcut was kept.",
            ),
        }[result]
        signalBus.info_bar_requested.emit("warning", message)

    def _show_key(self, card, value, modifier):
        normalized = GlobalHotkeyManager.normalize(str(value or "")) or ""
        with QSignalBlocker(card.lineEdit):
            card.lineEdit.setText(normalized.removeprefix(modifier + "+"))

    def _decorate_shortcut_card(self, card: LineEditCard, prefix: str):
        """在输入框前加上不可编辑的前缀 BodyLabel，例如 Ctrl+ 或 Alt+。"""
        label = BodyLabel(prefix, card)
        label.setWordWrap(False)
        label.setObjectName("shortcutPrefixLabel")
        label.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        label.setFixedWidth(48)
        layout = card.hBoxLayout
        idx = layout.indexOf(card.lineEdit)
        if idx >= 0:
            layout.insertWidget(idx, label)
            layout.insertSpacing(idx + 1, 4)
