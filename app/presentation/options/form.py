"""Rendering and editing a form never requires the task list or the main window."""

from dataclasses import dataclass, field

from app.desktop.contracts import FormTarget


@dataclass(frozen=True, slots=True)
class FormState:
    binding: FormTarget
    structure: dict = field(repr=False)
    values: dict = field(repr=False)
    unread: tuple[str, ...] = ()

    @property
    def kind(self):
        value = self.structure.get("type")
        return value if isinstance(value, str) else "task"

    @property
    def has_fields(self):
        return any(
            isinstance(v, dict) and "type" in v
            for k, v in self.structure.items()
            if k != "description"
        )

    @property
    def description(self):
        return self.structure.get("description") or ""


class FormViewModel:
    def __init__(self, options):
        self.options = options

    def snapshot(self) -> FormState:
        binding = self.options.binding
        return FormState(
            binding,
            self.options.get_form_structure() or {},
            self.options.form_values(binding),
            tuple(self.options.get_visible_unread_options(binding.task_id)),
        )

    def current(self, binding):
        return self.options.binding == binding

    def edit(self, binding, key, value):
        return self.options.edit(binding, key, value)
