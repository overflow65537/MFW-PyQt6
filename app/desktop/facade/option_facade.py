from typing import Any

from app.common.constants import _CONTROLLER_, _RESOURCE_
from app.core.item import TaskItem
from app.desktop.contracts import FormField, FormTarget
from app.desktop.controller_fields import (
    BOOLEAN_FIELDS,
    METHODS,
    controller_profiles,
    project_controller,
)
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

    def device_search(self):
        from app.desktop.device_discovery import DeviceSearch

        return DeviceSearch(lambda target: target == self.binding)

    def controllers(self):
        return controller_profiles(self._service.task_service.interface)

    def controller_methods(self):
        return snapshot(METHODS)

    def controller_values(self, target: FormTarget, profile):
        raw = self.get_options()
        values = project_controller(profile, raw.get(profile.name, {}))
        values["device_name"] = raw.get(profile.name, {}).get("device_name")
        return self.form_values(target, "device", values)

    def agent_values(self, target: FormTarget):
        interface = self._service.task_service.interface
        agent = interface.get("agent", {})
        agent = agent if isinstance(agent, dict) else {}
        saved = self.get_options()
        values = {
            "gpu": saved.get("gpu", -1),
            "agent_timeout": saved.get("agent_timeout", agent.get("timeout", 30)),
            "agent_embedded": saved.get("agent_embedded", agent.get("embedded", False)),
            "custom": saved.get("custom", interface.get("custom", "")),
        }
        if not isinstance(values["custom"], str):
            values["custom"] = ""
        return self.form_values(target, "agent", values)

    def update_controller_options(self, target, key, value):
        if target.task_id != _CONTROLLER_:
            return False
        kind = "input" if key in ("agent_timeout", "custom") else "choice"
        return self.edit(target, FormField((key,), kind=kind, area="agent"), value)

    def update_controller_field(self, target: FormTarget, key: str, value: Any) -> bool:
        if target.task_id != _CONTROLLER_:
            return False
        kind = "choice" if key in METHODS or key in BOOLEAN_FIELDS else "input"
        return self.edit(target, FormField((key,), kind=kind, area="device"), value)

    def update_controller_device(self, target, device_name, info):
        if target.task_id != _CONTROLLER_ or not target.controller:
            return False
        payload = snapshot(info)
        saved = self.get_options().get(target.controller, {})
        if not saved.get("auto_fill_emulator_launch"):
            payload.pop("emulator_path", None)
            payload.pop("emulator_params", None)
        return self._edits.command(
            target,
            "Device",
            self._service.update_controller_device,
            target.controller,
            device_name,
            payload,
        )

    def update_controller_selection(self, target: FormTarget, name: str) -> bool:
        if target.task_id != _CONTROLLER_:
            return False
        interface = self._service.task_service.interface
        info = next(
            (v for v in interface.get("controller", []) if v.get("name") == name), None
        )
        if not info:
            return False
        return self._edits.command(
            target, "Controller", self._service.update_controller_selection, name, info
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
