"""Compile one isolated configuration. The GUI preview uses the same resolver."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path

from app.common.constants import _CONTROLLER_, _PRETASK_, _RESOURCE_
from app.core.config.prepare import ConfigDefaults
from app.core.item import ConfigItem, TaskItem
from app.core.model import CoreError, RunMode
from app.core.run_rule import (
    default_run_rule_config,
    merge_run_rule_configs,
    migrate_task_state,
    normalize_run_rule_config,
)
from app.core.utils.active_options import OptionResolver, is_applicable, selection_name
from app.core.utils.hotkey_keycode import resolve_controller_type
from app.core.utils.option_checkbox import collect_checkbox_violations
from app.core.utils.option_secret import mask_option_tree
from app.core.utils.pipeline_helper import (
    _deep_merge_dict,
    get_controller_option_pipeline_override,
    get_pipeline_override_from_task_option,
)
from app.core.utils.task_options import sync_task_options, with_option_defaults


@dataclass(frozen=True, slots=True)
class PreparedTask:
    task: TaskItem = field(repr=False)
    entry: str
    override: dict = field(repr=False)
    options: dict = field(repr=False)
    rule: dict = field(repr=False)


@dataclass(frozen=True, slots=True)
class PreTask:
    index: int
    executable: str
    args: tuple[str, ...] = field(repr=False)
    options: dict | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class DeviceSpec:
    bundle: Path
    controller: dict = field(repr=False)
    settings: dict = field(repr=False)
    resource: dict = field(repr=False)


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    config_id: str
    bundle_name: str
    mode: RunMode
    device: DeviceSpec
    pretasks: tuple[PreTask, ...]
    tasks: tuple[PreparedTask, ...]
    agents: tuple[dict, ...] = field(repr=False)
    warnings: tuple[str, ...] = ()


def _definition(interface: dict, kind: str, name: str) -> dict:
    matches = [d for d in interface.get(kind, []) if d.get("name") == name]
    if len(matches) != 1:
        raise CoreError(f"INVALID_{kind.upper()}", name, name=name)
    return matches[0]


def resolve_device(config: ConfigItem, interface: dict, bundle: Path) -> DeviceSpec:
    """Only the data needed to open a device. No task compilation or execution."""
    base = {t.item_id: t.task_option for t in config.tasks if t.is_base_task()}
    settings = deepcopy(base.get(_CONTROLLER_, {}))
    name = selection_name(settings.get("controller_type"))
    selected = selection_name(base.get(_RESOURCE_, {}).get("resource"))
    definition = _definition(interface, "controller", name)
    resource = _definition(interface, "resource", selected)
    if not is_applicable(resource, name, selected):
        raise CoreError(
            "INCOMPATIBLE_CONTROLLER", name, controller=name, resource=selected
        )
    return DeviceSpec(bundle, deepcopy(definition), settings, deepcopy(resource))


def refresh_visibility(tasks: list[TaskItem], interface: dict) -> None:
    base = {t.item_id: t.task_option for t in tasks if t.is_base_task()}
    resource = selection_name(base.get(_RESOURCE_, {}).get("resource"))
    controller = selection_name(base.get(_CONTROLLER_, {}).get("controller_type"))
    definitions = {d["name"]: d for d in interface.get("task", []) if d.get("name")}
    for task in tasks:
        task.is_hidden = not task.is_base_task() and not is_applicable(
            definitions.get(task.name, {}), controller, resource
        )


def rule_config(declared: dict | None, saved: dict | None) -> dict:
    default = (
        normalize_run_rule_config(declared) if declared else default_run_rule_config()
    )
    if isinstance(saved, dict):
        return merge_run_rule_configs(default, normalize_run_rule_config(saved))
    return default


def _check(options: dict, interface: dict) -> None:
    errors = collect_checkbox_violations(options, interface.get("option", {}))
    if errors:
        first = errors[0]
        count = first.min_count if first.kind == "min" else first.max_count
        label = first.option_label or first.option_name
        raise CoreError(
            "INVALID_OPTION",
            f"{label} ({first.kind} {count})",
            name=label,
            limit=first.kind,
            count=count,
        )


def _base_override(resolver: OptionResolver, controller: dict, resource: dict) -> dict:
    interface = resolver.interface
    settings = resolver.settings(resource.get("setting_options", {}))
    values = resolver.for_scope("resource", resource.get("resource_options", {}))
    control = resolver.for_scope("controller", controller.get("controller_options", {}))
    for options in (settings, values, control):
        _check(options, interface)
    merged = get_pipeline_override_from_task_option(
        interface,
        {"resource_options": values},
        _RESOURCE_,
        settings,
        controller_type=resolve_controller_type(interface, resolver.controller),
    )
    _deep_merge_dict(
        merged,
        get_controller_option_pipeline_override(
            interface,
            {"controller_type": resolver.controller, "controller_options": control},
        ),
    )
    return merged


def compile_task(
    task: TaskItem, resolver: OptionResolver, defaults: dict
) -> PreparedTask:
    """One implementation for both preview and execution, including nested options."""
    if task.is_builtin_task():
        return PreparedTask(task, "", {}, task.task_option, {})
    definition = _definition(resolver.interface, "task", task.name)
    entry = definition.get("entry")
    if not entry:
        raise CoreError("MISSING_ENTRY", task.name)
    options = resolver.resolve(definition.get("option"), task.task_option)
    _check(options, resolver.interface)
    merged = deepcopy(defaults)
    override = definition.get("pipeline_override")
    if isinstance(override, dict):
        _deep_merge_dict(merged, override)
    _deep_merge_dict(
        merged,
        get_pipeline_override_from_task_option(
            resolver.interface,
            options,
            task.item_id,
            controller_type=resolve_controller_type(
                resolver.interface, resolver.controller
            ),
        ),
    )
    saved = task.task_option.get("_speedrun_config")
    rule = rule_config(definition.get("speedrun"), saved)
    migrate_task_state(task.task_option, saved)
    return PreparedTask(task, str(entry), merged, options, rule)


def _pretasks(resolver: OptionResolver, saved: dict):
    values = saved.get("pretask_entries", [])
    for index, item in enumerate(resolver.interface.get("pretask", [])):
        if not is_applicable(item, resolver.controller, resolver.resource):
            continue
        exe = str(item.get("exec") or "").strip()
        if not exe:
            continue
        entry = values[index] if index < len(values) else {}
        names = item.get("option")
        options = None
        if names:
            if isinstance(names, str):
                names = [names]
            saved_options = with_option_defaults(
                names, entry.get("options", {}), resolver.interface.get("option", {})
            )
            options = resolver.resolve(names, saved_options)
            _check(options, resolver.interface)
        args = item.get("args")
        yield PreTask(
            index, exe, tuple(map(str, args)) if isinstance(args, list) else (), options
        )


def build_plan(
    config: ConfigItem,
    interface: dict,
    mode: RunMode = RunMode(),
    *,
    bundle: Path = Path("."),
    for_execution: bool = False,
) -> ExecutionPlan:
    """Compile a copy. Previews mask password inputs before resolving overrides."""
    config = deepcopy(config)
    interface = deepcopy(interface)
    ConfigDefaults.prepare_config(config, interface)
    sync_task_options(config.tasks, interface)
    refresh_visibility(config.tasks, interface)
    by_id = {t.item_id: t for t in config.tasks}
    if len(by_id) != len(config.tasks):
        raise CoreError("DUPLICATE_TASK_ID")
    if not for_execution:
        for task in config.tasks:
            task.task_option = mask_option_tree(
                task.task_option, interface.get("option")
            )
    device = resolve_device(config, interface, bundle)
    resolver = OptionResolver(
        interface, device.controller["name"], device.resource["name"]
    )
    overrides = _base_override(resolver, device.settings, by_id[_RESOURCE_].task_option)
    pre = tuple(_pretasks(resolver, by_id[_PRETASK_].task_option))
    warnings = []
    start = mode.start_from
    if start and start not in by_id:
        warnings.append("START_TASK_NOT_FOUND")
        start = None
    if mode.task_id and (
        mode.task_id not in by_id or by_id[mode.task_id].is_base_task()
    ):
        raise CoreError("INVALID_TASK", mode.task_id)

    selected = []
    for task in config.tasks:
        if start:
            if task.item_id != start:
                continue
            start = None
        if task.is_base_task() or (mode.task_id and task.item_id != mode.task_id):
            continue
        if task.is_checked and not task.is_hidden:
            selected.append(compile_task(task, resolver, overrides))

    raw = interface.get("agent") or []
    agents = [raw] if isinstance(raw, dict) else raw
    if not isinstance(agents, list) or any(not isinstance(a, dict) for a in agents):
        raise CoreError("INVALID_AGENT")
    return ExecutionPlan(
        config.item_id,
        config.bundle,
        mode,
        device,
        pre,
        tuple(selected),
        tuple(agents),
        tuple(warnings),
    )
