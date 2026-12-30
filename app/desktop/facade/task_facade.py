from typing import Any

from app.desktop.facade._snapshot import snapshot
from app.core.item import TaskItem
from app.desktop.task_service import TaskService
from app.desktop.contracts import EditorTarget


class TaskFacade:
    """任务域的显式 View API。"""

    def __init__(self, service: TaskService) -> None:
        self._service = service

    def _bind(self, service: TaskService) -> None:
        self._service = service

    @property
    def interface(self) -> dict[str, Any]:
        return snapshot(self._service.interface)

    @property
    def default_option(self) -> dict[str, Any]:
        return snapshot(self._service.default_option)

    def get_tasks(self) -> list[TaskItem]:
        return snapshot(self._service.get_tasks())

    def get_task(self, task_id: str) -> TaskItem | None:
        return snapshot(self._service.get_task(task_id))

    def has_visible_pretask(self) -> bool:
        return self._service.has_visible_pretask()

    @property
    def target(self) -> EditorTarget:
        return self._service.config_service.target

    def set_checked(self, target: EditorTarget, ids: list[str], checked: bool) -> bool:
        return self._service.set_checked(target, ids, checked)

    def mark_options_read(self, target: EditorTarget, task_id: str, names: list[str]) -> bool:
        if not self._service.config_service.accepts(target, write=False):
            return False
        return self._service.mark_options_read(task_id, names)

    def insert(self, target: EditorTarget, tasks: list[TaskItem], after: str | None = None) -> bool:
        return self._service.insert_tasks(target, snapshot(tasks), after)

    def remove(self, target: EditorTarget, task_id: str) -> bool:
        if not self._service.config_service.accepts(target):
            return False
        return self._service.delete_task(task_id)

    def reorder(self, target: EditorTarget, previous: list[str], order: list[str]) -> bool:
        return self._service.reorder_tasks(target, previous, order)

    def task_label(self, task_id: str) -> str | None:
        """Look up a log label without copying task options or the Interface."""
        task = self._service.get_task(task_id)
        if task is None:
            return None
        if task.is_builtin_task():
            definition = self._service.get_builtin_task_definition(task)
            if definition:
                label = self._service.builtin_task_loader.i18n_service.translate_text(
                    definition.label
                )
                if label:
                    return label
        for spec in self._service.interface.get("task", ()):
            if spec.get("name") == task.name:
                return str(spec.get("label") or task.name)
        return task.name


__all__ = ["TaskFacade"]
