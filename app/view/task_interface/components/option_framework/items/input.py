"""Render a PI input, with or without a group label."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QVBoxLayout

from app.common.signal_bus import signalBus
from app.core.utils.option_values import valid_input
from app.widget.path_line_edit import PathLineEdit

from .base import OptionItemBase
from .line_edit_factory import (
    connect_option_input_changed,
    create_option_line_edit,
    read_option_input,
    should_apply_input_default,
    write_option_input,
)


class InputOptionItem(OptionItemBase):
    def __init__(self, key: str, config: dict, parent=None):
        super().__init__(key, config, parent)
        self.control_widget = {}
        self.current_value = {}
        grouped = self.config_type == "inputs"
        if grouped:
            self.label = self._label(config, self.main_option_layout)
        fields = config.get("inputs") or [config]
        for part in fields:
            name = part.get("name", key)
            layout = QVBoxLayout()
            layout.setContentsMargins(10 if grouped else 0, 5, 10 if grouped else 0, 5)
            if grouped:
                self._label(part, layout)
            else:
                self.label = self._label({**config, **part}, layout)
            widget = create_option_line_edit(part)
            self.control_widget[name] = widget
            if should_apply_input_default(part):
                write_option_input(widget, part.get("default", ""))
            widget.setPlaceholderText(part.get("label") or name)
            layout.addWidget(widget)
            self.main_option_layout.addLayout(layout)
            self.current_value[name] = read_option_input(widget)
            self._bind(widget, name, part)
        self._animation_enabled = True

    def _label(self, part, layout):
        return self._create_label_with_optional_icon(
            part.get("label") or part.get("name", self.key),
            part.get("icon"),
            layout,
            part.get("description"),
        )

    def _bind(self, widget, name, part):
        invalid = False
        editor = widget.line_edit if isinstance(widget, PathLineEdit) else widget

        def changed(text):
            nonlocal invalid
            error = not valid_input(part, text)
            if part.get("verify") and hasattr(editor, "setError"):
                editor.setError(error)
            if error and not invalid and part.get("pattern_msg"):
                signalBus.info_bar_requested.emit("warning", part["pattern_msg"])
            invalid = error
            self.current_value[name] = text
            self.option_changed.emit(self.key, self.current_value)

        connect_option_input_changed(widget, changed)

    def set_value(self, value, skip_animation=True):
        if isinstance(value, dict) and isinstance(value.get("value"), dict):
            value = value["value"]
        if not isinstance(value, dict):
            value = {next(iter(self.control_widget)): value}
        for name, text in value.items():
            if name in self.control_widget:
                widget = self.control_widget[name]
                with QSignalBlocker(widget):
                    write_option_input(widget, text)
                    self.current_value[name] = read_option_input(widget)
