"""Projection of task snapshots into rows. Rows never retain option values."""

from dataclasses import dataclass

from app.common.constants import _CONTROLLER_, _PRETASK_, _RESOURCE_, _SETTING_
from app.core.item import TaskItem
from app.core.utils.active_options import (
    OptionResolver,
    is_applicable,
    selection_name,
)
from app.core.utils.option_secret import mask_secret_text, password_field_names
from app.core.utils.option_values import switch_key
from app.desktop.contracts import EditorTarget


@dataclass(frozen=True, slots=True)
class TaskRow:
    item_id: str
    name: str
    is_checked: bool
    base: bool
    allowed: bool
    icon: str
    summary: str
    unread_options: tuple[str, ...]

    def is_base_task(self) -> bool:
        return self.base


def _label(entries, value, *, switch=False):
    if value is None:
        return ""
    key = switch_key if switch else str
    for entry in entries or ():
        if isinstance(entry, dict) and key(entry.get("name")) == key(value):
            return str(entry.get("label") or value).strip()
    return str(value).strip()


def _values(tree, definitions):
    for key, entry in tree.items():
        definition = definitions.get(key)
        if not isinstance(definition, dict):
            continue
        secrets = password_field_names(definition)
        value = entry.get("value", entry) if isinstance(entry, dict) else entry
        if isinstance(value, dict):
            for name, text in value.items():
                if (
                    name in {"hidden", "branches"}
                    or text is None
                    or isinstance(text, (dict, list))
                ):
                    continue
                yield mask_secret_text(text) if name in secrets else str(text).strip()
        elif secrets:
            yield mask_secret_text(value)
        else:
            choices = value if isinstance(value, list) else [value]
            labels = [
                _label(
                    definition.get("cases", definition.get("options")),
                    v,
                    switch=definition.get("type") == "switch",
                )
                for v in choices
            ]
            yield "、".join(filter(None, labels))
        if isinstance(entry, dict):
            for group in entry.get("branches", {}).values():
                yield from _values(group, definitions)


def task_row(task: TaskItem, interface: dict, *, resolver=None, unread=None) -> TaskRow:
    spec = next(
        (d for d in interface.get("task", ()) if d.get("name") == task.name), {}
    )
    allowed = task.is_base_task() or bool(spec) or "task" not in interface
    definitions = interface.get("option", {})
    summary = ""
    if task.item_id == _CONTROLLER_:
        value = selection_name(task.task_option.get("controller_type"))
        summary = _label(interface.get("controller"), value)
    elif task.item_id == _RESOURCE_:
        value = selection_name(task.task_option.get("resource"))
        summary = _label(interface.get("resource"), value)
    elif not task.is_base_task() and allowed:
        resolver = resolver or OptionResolver(interface, "", "")
        tree = resolver.resolve(spec.get("option", list(definitions)), task.task_option)
        summary = " · ".join(filter(None, _values(tree, definitions)))
    names = task.unread_options if unread is None else unread
    return TaskRow(
        task.item_id,
        str(spec.get("label") or task.name),
        task.is_base_task() or (allowed and task.is_checked),
        task.is_base_task(),
        allowed,
        str(spec.get("icon") or ""),
        summary,
        tuple(definitions.get(k, {}).get("label") or k for k in names),
    )


def merge_visible_order(
    full: list[str], visible: list[str], requested: list[str]
) -> list[str]:
    """Replace only visible slots, refusing stale or repeated row IDs."""
    shown = set(visible)
    if (
        len(visible) != len(requested)
        or len(shown) != len(visible)
        or set(requested) != shown
        or [k for k in full if k in shown] != visible
    ):
        return []
    order = iter(requested)
    return [next(order) if k in shown else k for k in full]


def is_visible(task: TaskItem, show_pretask: bool) -> bool:
    if task.item_id == _PRETASK_:
        return show_pretask
    return task.item_id != _SETTING_ and not task.is_hidden


class TaskListViewModel:
    def __init__(self, tasks, options):
        self.tasks = tasks
        self.options = options
        self.target: EditorTarget | None = None
        self.order = []
        self.visible_ids = []

    @property
    def current(self):
        return self.target is not None and self.target == self.tasks.target

    def load(self):
        self.target = self.tasks.target
        self.interface = self.tasks.interface
        items = self.tasks.get_tasks()
        controller = next(
            (t.task_option for t in items if t.item_id == _CONTROLLER_), {}
        )
        resource = next((t.task_option for t in items if t.item_id == _RESOURCE_), {})
        self.resolver = OptionResolver(
            self.interface,
            selection_name(controller.get("controller_type")),
            selection_name(resource.get("resource")),
        )
        self.show_pretask = self.tasks.has_visible_pretask()
        self.order = [t.item_id for t in items]
        rows = [self.project(t) for t in items if is_visible(t, self.show_pretask)]
        self.visible_ids = [row.item_id for row in rows]
        return rows

    def project(self, task: TaskItem) -> TaskRow:
        unread = (
            self.options.get_visible_unread_options(task.item_id)
            if task.unread_options
            else ()
        )
        return task_row(task, self.interface, resolver=self.resolver, unread=unread)

    def row(self, task_id):
        task = self.tasks.get_task(task_id) if self.current else None
        if task and is_visible(task, self.show_pretask):
            return self.project(task)
        return None

    def refresh_order(self):
        items = self.tasks.get_tasks()
        self.order = [t.item_id for t in items]
        self.visible_ids = [
            t.item_id for t in items if is_visible(t, self.show_pretask)
        ]

    def select(self, key):
        return self.current and self.options.select_task(self.target, key)

    def set_checked(self, target: EditorTarget, ids: list[str], checked: bool):
        return (
            target == self.target
            and self.current
            and self.tasks.set_checked(target, ids, checked)
        )

    def reorder(self, requested):
        if not self.current:
            return False
        order = merge_visible_order(self.order, self.visible_ids, requested)
        if not order or not self.tasks.reorder(self.target, self.order, order):
            return False
        self.order, self.visible_ids = order, list(requested)
        return True

    def additions(self):
        if not self.current:
            return {}
        definitions = {
            d["name"]: d for d in self.interface.get("task", []) if d.get("name")
        }
        return {
            name: data
            for name, data in self.tasks.default_option.items()
            if is_applicable(
                definitions.get(name, {}),
                self.resolver.controller,
                self.resolver.resource,
            )
        }
