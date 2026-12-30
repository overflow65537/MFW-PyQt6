from typing import Any

from app.common.constants import _RESOURCE_
from app.core.item import TaskItem
from app.desktop.contracts import FormField, FormTarget
from app.desktop.facade._snapshot import snapshot
from app.desktop.form_edits import FormEdits
from app.desktop.option_service import OptionService


class OptionFacade:
    """选项域的显式 View API。"""

    def __init__(self, service: OptionService) -> None:
        self._service = service
        self._edits = FormEdits(service)

    def _bind(self, service: OptionService) -> None:
        self._service = service
        self._edits.service = service

    @property
    def binding(self) -> FormTarget:
        return self._edits.binding

    @property
    def has_drafts(self) -> bool:
        return self._edits.pending

    def edit(self, target: FormTarget, field: FormField, value: Any) -> bool:
        return self._edits.edit(target, field, snapshot(value))

    def form_values(self, target, area="task", saved=None):
        return self._edits.values(target, area, saved)

    def flush(self, target):
        return self._edits.flush(target)

    def forget(self, config_id, task_id=None):
        self._edits.forget(config_id, task_id)

    def select_task(self, target, task_id: str) -> bool:
        service = self._service
        if not service.task_service.config_service.accepts(target, write=False):
            return False
        return service.select_task(task_id)

    @property
    def current_task_id(self) -> str | None:
        return self._service.current_task_id

    @property
    def current_options(self) -> dict[str, Any]:
        return snapshot(self._service.get_options())

    def clear_selection(self) -> None:
        self._service.clear_selection()

    def get_options(self) -> dict[str, Any]:
        return snapshot(self._service.get_options())

    def reveal_options(self, options: Any) -> Any:
        return snapshot(self._service.reveal_options(snapshot(options)))

    def get_option(self, option_key: str) -> Any:
        return snapshot(self._service.get_option(option_key))

    def get_form_structure(self) -> dict[str, Any] | None:
        return snapshot(self._service.get_form_structure())

    def get_setting_form_structure(self) -> dict[str, Any]:
        return snapshot(self._service.get_setting_form_structure())

    def get_form_field(self, field_name: str) -> dict[str, Any] | None:
        return snapshot(self._service.get_form_field(field_name))

    def is_option_visible(self, option_def: dict[str, Any]) -> bool:
        return self._service.is_option_visible(snapshot(option_def))

    def get_visible_unread_options(self, task_id: str) -> list[str]:
        return self._service.get_visible_unread_options(task_id)

    def process_option_def(
        self,
        option_def: dict[str, Any],
        all_options: dict[str, Any],
        option_name: str = "",
    ) -> dict[str, Any]:
        return snapshot(
            self._service.process_option_def(
                snapshot(option_def),
                snapshot(all_options),
                option_name,
            )
        )

    def update_controller_options(self, options: dict[str, Any]) -> bool:
        return self._service.update_controller_options(snapshot(options))

    def update_controller_field(
        self,
        controller_name: str,
        controller_type: str,
        field_name: str,
        value: Any,
    ) -> bool:
        return self._service.update_controller_field(
            controller_name,
            controller_type,
            field_name,
            snapshot(value),
        )

    def update_controller_device(
        self,
        controller_name: str,
        device_name: str,
        device_info: dict[str, Any],
    ) -> bool:
        return self._service.update_controller_device(
            controller_name,
            device_name,
            snapshot(device_info),
        )

    def update_controller_selection(
        self,
        controller_name: str,
        controller_info: dict[str, Any],
    ) -> bool:
        return self._service.update_controller_selection(
            controller_name,
            snapshot(controller_info),
        )

    def normalize_post_action(
        self,
        action: dict[str, Any] | None,
    ) -> dict[str, Any]:
        return snapshot(self._service.normalize_post_action(snapshot(action)))

    def get_current_speedrun_config(self) -> dict[str, Any]:
        return snapshot(self._service.get_current_speedrun_config())

    def get_current_run_rule_state(self) -> dict[str, Any]:
        return snapshot(self._service.get_current_run_rule_state())

    def update_speedrun_config(self, target: FormTarget, config: dict) -> bool:
        if target != self.binding:
            return False
        candidate = snapshot(config)
        saved = self.get_current_speedrun_config()
        if not saved:
            return False
        # The expression is independently validated and may have a failed draft.
        candidate["rule"]["expression"] = saved["rule"]["expression"]
        return self._edits.command(
            target, "Run rule", self._service.update_speedrun_config, candidate
        )

    def resources(self):
        return snapshot(self._service.compatible_resources())

    def update_resource_selection(self, target: FormTarget, resource_name: str) -> bool:
        if target.task_id != _RESOURCE_ or not any(
            item["name"] == resource_name for item in self.resources()
        ):
            return False
        return self._edits.command(
            target, "Resource", self._service.update_resource_selection, resource_name
        )

    def scoped_form(self, area: str) -> dict:
        return snapshot(self._service.scoped_form(area))

    def pretask_form(self):
        return snapshot(self._service.pretask_form())

    def pretask_values(self):
        return self._service.pretask_values(self.get_options())

    def get_task(self, task_id: str) -> TaskItem | None:
        return snapshot(self._service.task_service.get_task(task_id))
