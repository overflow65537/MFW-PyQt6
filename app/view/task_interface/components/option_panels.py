"""Self-contained option panels. The host owns the page and description animation."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CheckBox, ComboBox, LineEdit

from app.common.fluent_tooltip import apply_fluent_tooltip
from app.desktop.contracts import FormField
from app.presentation.options.panels import ResourceViewModel
from app.widget.path_line_edit import PathLineEdit

from .option_framework import OptionFormWidget


def _column(parent):
    column = QVBoxLayout(parent)
    column.setContentsMargins(0, 0, 0, 0)
    return column


class PreTaskPanel(QWidget):
    def __init__(self, options, state):
        super().__init__()
        layout = _column(self)
        entries = state.structure.get("entries", ())
        self.toggles = {}
        if not entries:
            layout.addWidget(BodyLabel(self.tr("No pretask configured")))
            return
        self.form = OptionFormWidget()
        layout.addWidget(self.form)
        binding = state.binding
        values = options.form_values(binding, "pretask", options.pretask_values())
        saved = state.values.get("pretask_entries", [])
        for item in entries:
            index = item["index"]
            entry = saved[index] if index < len(saved) else {}
            toggle = CheckBox(item["label"])
            toggle.setChecked(bool(entry.get("enabled", True)))
            if item.get("description"):
                apply_fluent_tooltip(toggle, item["description"])
            self.form.main_layout.addWidget(toggle)
            self.toggles[index] = toggle
            for key, spec in item["options"].items():
                self.form.append_field(key, spec, values)
            toggle.toggled.connect(lambda checked, i=index: self._toggle(options, binding, i, checked))
        self.form.bind_fields(
            lambda key, value: options.edit(binding, key, value), area="pretask"
        )

    def _toggle(self, options, binding, index, checked):
        if not options.set_pretask_enabled(binding, index, checked):
            toggle = self.toggles[index]
            with QSignalBlocker(toggle):
                toggle.setChecked(not checked)


class ResourcePanel(QWidget):
    def __init__(self, options, state, describe):
        super().__init__()
        self.model = ResourceViewModel(options, state.binding)
        self.describe = describe
        self.column = _column(self)
        self.column.addWidget(BodyLabel(self.tr("Resource settings")))
        self.combo = ComboBox()
        for entry in self.model.resources:
            self.combo.addItem(
                entry.get("label") or entry["name"], userData=entry["name"]
            )
        self.column.addWidget(self.combo)
        self.combo.setCurrentIndex(self.model.index)
        self.body = None
        self.forms = []
        self._render_sections()
        self.combo.currentIndexChanged.connect(self._select)

    def _select(self, index):
        if self.model.select(index):
            self._render_sections()
        else:
            with QSignalBlocker(self.combo):
                self.combo.setCurrentIndex(self.model.index)

    def _render_sections(self):
        if self.body is not None:
            self.column.removeWidget(self.body)
            self.body.hide()
            self.body.deleteLater()
        self.body = QWidget()
        self.column.addWidget(self.body)
        column = _column(self.body)
        self.forms.clear()
        binding = self.model.binding
        options = self.model.options
        for section in self.model.sections():
            if section.area == "setting":
                label = BodyLabel(section.title or self.tr("Setting"))
                label.setStyleSheet("font-size: 16px; font-weight: 600;")
                column.addWidget(label)
            form = OptionFormWidget()
            form.build_from_structure(section.structure, section.values)
            form.bind_fields(
                lambda key, value: options.edit(binding, key, value), area=section.area
            )
            self.forms.append(form)
            column.addWidget(form)
        index = self.model.index
        entry = self.model.resources[index] if index >= 0 else {}
        self.describe(entry.get("description", ""), True)


class PostActionPanel(QWidget):
    def __init__(self, options, configs, state):
        super().__init__()
        self.options = options
        self.binding = state.binding
        column = _column(self)
        column.addWidget(BodyLabel(self.tr("Finish")))
        column.addSpacing(8)
        self.action_boxes = {}
        labels = {
            "always_run": self.tr("always run"),
            "none": self.tr("Do nothing"),
            "close_controller": self.tr("Close controller"),
            "run_program": self.tr("Run other program"),
            "run_other": self.tr("Run other configuration"),
            "close_software": self.tr("Close software"),
            "shutdown": self.tr("Shutdown"),
        }
        for key, label in labels.items():
            checkbox = CheckBox(label)
            checkbox.toggled.connect(lambda value, k=key: self._change(k, value))
            column.addWidget(checkbox)
            self.action_boxes[key] = checkbox
            if key == "always_run":
                apply_fluent_tooltip(
                    checkbox,
                    self.tr(
                        "Whether to run the post-action regardless of success or failure"
                    ),
                )
                column.addSpacing(8)
        column.addSpacing(12)
        column.addWidget(BodyLabel(self.tr("Select the configuration to run")))
        self.configs = ComboBox()
        for config in configs.list_configs():
            self.configs.addItem(
                config["name"] or self.tr("Unnamed Configuration"),
                userData=config["item_id"],
            )
        column.addWidget(self.configs)
        self.configs.currentIndexChanged.connect(
            lambda i: self._change("target_config", self.configs.itemData(i))
        )
        self.program_path = PathLineEdit()
        self.program_args = LineEdit()
        self.program_path.setPlaceholderText(self.tr("Select executable path"))
        self.program_args.setPlaceholderText(self.tr("Extra startup arguments"))
        self.program_widgets = []
        for label, control, key in (
            (self.tr("Program path"), self.program_path, "program_path"),
            (self.tr("Program arguments"), self.program_args, "program_args"),
        ):
            title = BodyLabel(label)
            column.addWidget(title)
            column.addWidget(control)
            self.program_widgets.extend([title, control])
            control.textChanged.connect(
                lambda text, name=key: self._change(name, text, text_input=True)
            )
        self._render()

    def _change(self, name, value, *, text_input=False):
        field = FormField(
            (name,), kind="input" if text_input else "action", area="action"
        )
        self.options.edit(self.binding, field, value)
        if not text_input and self.binding == self.options.binding:
            self._render()

    def _render(self):
        saved = self.options.normalize_post_action(
            self.options.get_option("post_action")
        )
        state = self.options.form_values(self.binding, "action", saved)
        for key, checkbox in self.action_boxes.items():
            with QSignalBlocker(checkbox):
                checkbox.setChecked(bool(state[key]))
        with QSignalBlocker(self.configs):
            key = state["target_config"]
            index = self.configs.findData(key)
            if key and index < 0:
                self.configs.addItem(self.tr("Unknown config"), userData=key)
                index = self.configs.findData(key)
            self.configs.setCurrentIndex(max(0, index))
        self.configs.setEnabled(state["run_other"])
        with (
            QSignalBlocker(self.program_path),
            QSignalBlocker(self.program_args),
        ):
            self.program_path.setText(state["program_path"])
            self.program_args.setText(state["program_args"])
        for widget in self.program_widgets:
            widget.setEnabled(state["run_program"])
