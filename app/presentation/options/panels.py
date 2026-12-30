"""Projection of special tasks and grouped settings, independent of QWidget."""

from dataclasses import dataclass, field

from app.desktop.contracts import FormField, FormTarget


@dataclass(frozen=True, slots=True)
class Section:
    area: str
    structure: dict
    values: dict = field(repr=False)
    title: str = ""


class ResourceViewModel:
    def __init__(self, options, binding):
        self.options = options
        self.binding = binding
        self.resources = self.options.resources()

    @property
    def index(self):
        return next(
            (
                i
                for i, r in enumerate(self.resources)
                if r["name"] == self.binding.resource
            ),
            -1,
        )

    def select(self, index):
        if not 0 <= index < len(self.resources):
            return False
        name = self.resources[index]["name"]
        if not self.options.update_resource_selection(self.binding, name):
            return False
        self.binding = self.options.binding
        return True

    def sections(self):
        if self.binding != self.options.binding:
            return
        raw = self.options.get_options()
        schema = self.options.scoped_form("resource")
        if schema:
            # Old files may still keep resource fields at their root.
            values = {
                **{k: raw[k] for k in schema if k in raw},
                **raw.get("resource_options", {}),
            }
            values = self.options.reveal_options(values)
            yield Section(
                "resource",
                schema,
                self.options.form_values(self.binding, "resource", values),
            )
        settings = self.options.get_setting_form_structure()
        saved = self.options.reveal_options(raw.get("setting_options", {}))
        values = self.options.form_values(self.binding, "setting", saved)
        for section in settings.get("sections", ()):
            fields = {key: settings[key] for key in section["option"]}
            yield Section(
                "setting",
                fields,
                values,
                section.get("label") or section.get("name", ""),
            )


class RuleViewModel:
    def __init__(self, options):
        self.options = options
        self.binding: FormTarget | None = None
        self.expression = ""

    def load(self, binding):
        self.binding = binding
        config = self.options.get_current_speedrun_config()
        if config:
            config["rule"] = self.options.form_values(binding, "rule", config["rule"])
            self.expression = config["rule"]["expression"]
        return config, self.options.get_current_run_rule_state()

    def save(self, config):
        expression = config["rule"]["expression"]
        if expression != self.expression:
            self.expression = expression
            # Keep the text on screen even when invalid. Other controls always
            # submit against the last committed expression.
            self.options.edit(
                self.binding,
                FormField(("expression",), kind="input", area="rule"),
                expression,
            )
            return True
        return self.options.update_speedrun_config(self.binding, config)
