"""Desktop policy for resource checks and editor repairs, before execution."""

from __future__ import annotations

from app.common.constants import _CONTROLLER_, _RESOURCE_
from app.core.model import CoreError
from app.core.plan import resolve_device
from app.core.runner.inputs import read_inputs
from app.core.utils.active_options import is_applicable, selection_name
from app.desktop.resource_pipeline_check import (
    check_resource_pipeline,
    format_pipeline_issue,
)
from app.core.utils.task_options import sync_task_options


def controller_hint(interface: dict, controller: str, resource: str) -> dict:
    labels = {}
    for item in interface.get("controller", []):
        name = item.get("name")
        if name:
            labels[name] = str(item.get("label") or "").strip() or name
    definition = next(
        (r for r in interface.get("resource", []) if r.get("name") == resource), {}
    )
    allowed = definition.get("controller")
    if isinstance(allowed, str):
        allowed = [allowed] if allowed.strip() else None
    by_name = {name.casefold(): label for name, label in labels.items()}
    return {
        "controller_name": controller,
        "controller_display_name": by_name.get(controller.casefold(), controller),
        "resource_name": resource,
        "supported_controllers": [
            by_name.get(name.casefold(), name) for name in allowed or labels
        ],
    }


def _repair(interface, base):
    for controller in interface.get("controller", []):
        name = controller.get("name")
        if not name:
            continue
        for item in interface.get("resource", []):
            resource = item.get("name")
            if resource and is_applicable(item, name, resource):
                base[_CONTROLLER_]["controller_type"] = name
                base[_RESOURCE_]["resource"] = resource
                return True
    return False


class DesktopInputs:
    """Called on a worker with the execution lock held. No Qt or editor selection."""

    def __init__(self):
        self.changed = False
        self.hint = {}

    def __call__(self, repo, root, config_id, mode):
        self.changed = False
        self.hint = {}
        inputs = read_inputs(repo, root, config_id)
        config, interface = inputs.config, inputs.interface
        base = {t.item_id: t.task_option for t in config.tasks if t.is_base_task()}
        self.hint = controller_hint(
            interface,
            selection_name(base[_CONTROLLER_].get("controller_type")),
            selection_name(base[_RESOURCE_].get("resource")),
        )

        def save():
            if not repo.save_config(
                config_id, config.to_dict(), original=config._original
            ):
                raise CoreError("CONFIG_SAVE_FAILED")
            self.changed = True

        try:
            device = resolve_device(config, interface, inputs.bundle)
        except CoreError as exc:
            if exc.code not in (
                "INVALID_CONTROLLER",
                "INVALID_RESOURCE",
                "INCOMPATIBLE_CONTROLLER",
            ):
                raise
            if _repair(interface, base):
                save()
                # Never run the new target without a second explicit start.
                raise CoreError("SELECTION_RESET", reason=exc.code) from exc
            raise

        if sync_task_options(config.tasks, interface):
            save()
        if any(
            not task.is_builtin_task()
            and not task.is_base_task()
            and task.is_checked
            and (not mode.task_id or mode.task_id == task.item_id)
            for task in config.tasks
        ):
            for paths in (
                device.resource.get("path"),
                device.controller.get("attach_resource_path"),
            ):
                if isinstance(paths, str):
                    paths = [paths]
                for raw in paths or []:
                    relative = (
                        str(raw).replace("{PROJECT_DIR}", "").strip().lstrip("\\/")
                    )
                    directory = (inputs.bundle / relative).resolve()
                    if not directory.is_dir():
                        continue
                    issues = check_resource_pipeline(directory)
                    if issues:
                        raise CoreError(
                            "PIPELINE_CHECK_FAILED",
                            "\n".join(map(format_pipeline_issue, issues)),
                        )
        return inputs
