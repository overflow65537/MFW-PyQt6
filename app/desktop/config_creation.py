"""Build complete, detached configurations before publishing their IDs."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from app.common.constants import _CONTROLLER_, _RESOURCE_
from app.core.config.prepare import ConfigDefaults
from app.core.item import ConfigItem
from app.core.utils.active_options import is_applicable, selection_name
from app.desktop.contracts import ConfigTemplate
from app.utils.version_policy import resource_version_from_interface

if TYPE_CHECKING:
    from app.desktop.task_service import TaskService


def controller_for(interface: dict, bundle: str, current: ConfigItem | None = None) -> str:
    """Only a configuration belonging to this bundle can supply a controller name."""
    names = [
        entry["name"] for entry in interface.get("controller", [])
        if isinstance(entry, dict) and entry.get("name")
    ]
    if current and current.bundle == bundle:
        for task in current.tasks:
            if task.item_id == _CONTROLLER_:
                selected = selection_name(task.task_option.get("controller_type"))
                if selected in names:
                    return selected
    return names[0] if names else ""


def _compatible_resource(interface: dict, controller: str) -> str:
    return next((
        entry["name"] for entry in interface.get("resource", [])
        if isinstance(entry, dict) and entry.get("name")
        and is_applicable(entry, controller, entry["name"])
    ), "")


def available_presets(interface: dict, controller: str, *, startup: bool = False):
    """Return the same ordered choices for preview, submission and first launch."""
    presets = interface.get("preset")
    if not isinstance(presets, list):
        return
    resource = _compatible_resource(interface, controller)
    for preset in presets:
        if not isinstance(preset, dict) or not isinstance(preset.get("name"), str):
            continue
        key = preset["name"].strip()
        if not key or startup and key.casefold() == "default":
            continue
        allowed = preset.get("controller")
        if isinstance(allowed, str):
            allowed = [allowed] if allowed else []
        if allowed and (
            not isinstance(allowed, list) or controller not in allowed or not resource
        ):
            continue
        label = str(preset.get("label") or key).strip() or key
        yield key, label, preset


def config_template(
    bundle: str, path: Path, interface: dict, current: ConfigItem,
) -> ConfigTemplate | None:
    for section in ("resource", "controller"):
        entries = interface.get(section)
        if (
            not isinstance(entries, list) or not entries
            or not isinstance(entries[0], dict) or not entries[0].get("name")
        ):
            return None
    controller = controller_for(interface, bundle, current)
    presets = tuple((key, label) for key, label, _ in available_presets(interface, controller))
    return ConfigTemplate(
        bundle, path, resource_version_from_interface(interface), presets, controller
    )


def build_config(
    tasks: TaskService, config: ConfigItem, controller: str,
    preset: dict | None = None, shared_tasks: list | None = None,
) -> None:
    """Use only a controller name and compatible resource, never old device settings."""
    interface = tasks.interface
    if shared_tasks is None and preset and preset.get("controller"):
        ConfigDefaults.prepare_config(config, interface)
        resource = _compatible_resource(interface, controller)
        if not resource:
            raise ValueError("No resource for the selected controller")
        for task in config.tasks:
            if task.item_id == _CONTROLLER_:
                task.task_option["controller_type"] = controller
            elif task.item_id == _RESOURCE_:
                task.task_option["resource"] = resource
    tasks.build_initial_tasks(config, interface, preset, shared_tasks)


def initial_configs(tasks: TaskService, bundle: str) -> list[ConfigItem]:
    interface = tasks.interface
    controller = controller_for(interface, bundle)
    presets = list(available_presets(interface, controller, startup=True))
    used = set()
    items = []
    for _, label, preset in presets or [("", "Default Config", None)]:
        name = label
        counter = 2
        while name in used:
            name = f"{label} ({counter})"
            counter += 1
        used.add(name)
        config = ConfigItem(name, ConfigItem.generate_id(), [], [], bundle)
        build_config(tasks, config, controller, preset)
        items.append(config)
    return items
