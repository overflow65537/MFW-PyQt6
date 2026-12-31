from typing import Any, ClassVar

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import PrimaryPushButton

from app.utils.logger import logger

from .base import OptionItemBase


class _HotkeyCaptureButton(QWidget):
    """快捷键捕获按钮"""

    captured = Signal(str)
    CAPTURE_TEXT = "..."
    _MODIFIER_NAMES: ClassVar[dict[int, str]] = {
        Qt.Key.Key_Control: "Ctrl",
        Qt.Key.Key_Shift: "Shift",
        Qt.Key.Key_Alt: "Alt",
        Qt.Key.Key_Meta: "Meta",
    }

    def __init__(
        self,
        hotkey_name: str,
        default_text: str = "",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._hotkey_name = hotkey_name
        self._capturing = False
        self._pending_modifiers: list[int] = []
        self._current_key = default_text

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(36)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._button = PrimaryPushButton(self)
        self._button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._button.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self._button.setMinimumHeight(36)
        self._update_text()

        layout.addWidget(self._button)

        self._button.clicked.connect(self._on_clicked)

    def _update_text(self):
        if self._capturing:
            self._button.setText(self.CAPTURE_TEXT)
        elif self._current_key:
            self._button.setText(self._current_key)
        else:
            self._button.setText(self.tr("Click to set hotkey"))

    def _on_clicked(self):
        self._start_capture()

    def _start_capture(self):
        self._capturing = True
        self._pending_modifiers.clear()
        self._update_text()
        self.setFocus()
        self.grabKeyboard()

    def _finish_capture(self, key_text: str = ""):
        self._capturing = False
        self._pending_modifiers.clear()
        if key_text:
            self._current_key = key_text
        self._update_text()
        self.releaseKeyboard()
        if key_text:
            self.captured.emit(key_text)

    def focusNextPrevChild(self, forward: bool) -> bool:
        # QWidget 会先用 Tab / Shift+Tab 切换焦点，未切换时才交给 keyPressEvent。
        return not self._capturing and super().focusNextPrevChild(forward)

    def focusOutEvent(self, event):
        if self._capturing:
            self._finish_capture()
        super().focusOutEvent(event)

    def keyPressEvent(self, event: QKeyEvent):
        if not self._capturing:
            super().keyPressEvent(event)
            return

        event.accept()
        if event.isAutoRepeat():
            return

        key = event.key()
        if key in (Qt.Key.Key_unknown, Qt.Key.Key_Escape):
            self._finish_capture()
            return

        # 等松开时再确认单独按下的修饰键，给 Ctrl+A 等组合键留出录入机会。
        if key in self._MODIFIER_NAMES:
            if key not in self._pending_modifiers:
                self._pending_modifiers.append(key)
            return
        if key == Qt.Key.Key_AltGr:
            return

        modifiers = event.modifiers()
        if key == Qt.Key.Key_Backtab:
            key = Qt.Key.Key_Tab
            modifiers |= Qt.KeyboardModifier.ShiftModifier
        key_code = modifiers.value | key
        key_text = QKeySequence(key_code).toString(
            QKeySequence.SequenceFormat.PortableText
        )
        self._finish_capture(key_text)

    def keyReleaseEvent(self, event: QKeyEvent):
        if not self._capturing:
            super().keyReleaseEvent(event)
            return

        event.accept()
        if not event.isAutoRepeat() and event.key() in self._pending_modifiers:
            self._finish_capture(
                "+".join(self._MODIFIER_NAMES[key] for key in self._pending_modifiers)
            )

    def key(self) -> str:
        return self._current_key

    def set_key(self, key_text: str):
        self._current_key = key_text
        if not self._capturing:
            self._update_text()


class HotkeyOptionItem(OptionItemBase):
    """快捷键捕获选项项"""

    def __init__(
        self, key: str, config: dict[str, Any], parent: OptionItemBase | None = None
    ):
        config["type"] = "hotkey"
        super().__init__(key, config, parent)
        self._capture_buttons: dict[str, _HotkeyCaptureButton] = {}
        self.init_ui()
        self.init_config()
        self._animation_enabled = True

    def init_ui(self):
        main_label_text = self.config.get("label")
        if main_label_text:
            self.label = self._create_label_with_optional_icon(
                main_label_text,
                self.config.get("icon"),
                self.main_option_layout,
                self.config.get("description"),
            )

        self.control_widget = {}
        hotkeys = self.config.get("hotkeys", [])

        for hotkey_item in hotkeys:
            hotkey_name = hotkey_item.get("name", "")
            hotkey_label = hotkey_item.get("label", hotkey_name)
            hotkey_desc = hotkey_item.get("description")
            default_value = hotkey_item.get("default", "")

            container = QVBoxLayout()
            container.setContentsMargins(10, 5, 10, 5)

            self._create_label_with_optional_icon(
                hotkey_label,
                hotkey_item.get("icon"),
                container,
                hotkey_desc,
            )

            capture_btn = _HotkeyCaptureButton(hotkey_name, default_value, parent=self)
            container.addWidget(capture_btn)
            self.main_option_layout.addLayout(container)

            capture_btn.captured.connect(
                lambda text, key=hotkey_name: self._changed(key, text)
            )
            self.control_widget[hotkey_name] = capture_btn
            self._capture_buttons[hotkey_name] = capture_btn

    def _changed(self, name, text):
        self.current_value[name] = text
        self.option_changed.emit(self.key, self.current_value)

    def init_config(self):
        if isinstance(self.control_widget, dict):
            self.current_value = {
                name: btn.key() for name, btn in self.control_widget.items()
            }

    def _unwrap_value(self, value: Any) -> Any:
        if isinstance(value, dict) and "value" in value:
            return value["value"]
        return value

    def set_value(self, value: Any, skip_animation: bool = True):
        hotkey_value = self._unwrap_value(value)

        if isinstance(self.control_widget, dict):
            if isinstance(hotkey_value, dict):
                for name, key_text in hotkey_value.items():
                    if name in self.control_widget:
                        btn = self.control_widget[name]
                        btn.set_key(str(key_text))
                        if isinstance(self.current_value, dict):
                            self.current_value[name] = str(key_text)
            else:
                logger.warning(
                    f"hotkey type expects dict value, got: {type(hotkey_value)}"
                )
        else:
            logger.warning("hotkey controls not initialized, cannot set value")


__all__ = ["HotkeyOptionItem"]
