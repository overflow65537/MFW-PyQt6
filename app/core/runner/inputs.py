"""One run's local inputs. Never consult the active editor or install resources."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.common.constants import _CONTROLLER_
from app.core.builtin_i18n_defaults import DEFAULT_BUILTIN_TRANSLATIONS
from app.core.builtin_task_loader import BuiltinTaskLoader, build_effective_interface
from app.core.config.interface import InterfaceDocument, interface_path
from app.core.config.locks import ConfigBusy, bundle_lock
from app.core.config.prepare import ConfigDefaults
from app.core.config.repository import ConfigLoadError, JsonConfigRepository
from app.core.config.settings import CoreSettings
from app.core.item import ConfigItem
from app.core.model import CoreError, RunMode
from app.core.plan import DeviceSpec, ExecutionPlan, PreparedTask, resolve_device
from app.core.run_rule import (
    STATE_KEY,
    append_success,
    migrate_task_state,
    get_task_run_rule_state,
)
from app.core.service.i18n_service import I18nService
from app.core.utils.active_options import selection_name
from app.core.utils.option_secret import decrypt_secret_text, transform_option_tree


@dataclass(repr=False)
class RunInputs:
    config: ConfigItem
    bundle: Path
    settings: CoreSettings
    interface: dict
    builtins: BuiltinTaskLoader
    check_plan: Callable[[ExecutionPlan], None] | None = None

    def public_config(self) -> ConfigItem:
        from app.core.utils.option_secret import mask_option_tree

        config = ConfigItem.from_dict(self.config.to_dict())
        for task in config.tasks:
            task.task_option = mask_option_tree(
                task.task_option, self.interface.get("option")
            )
        return config

    def secrets(self) -> tuple[str, ...]:
        """Also filter echoes of PI password inputs from pretask / Agent output."""
        values = set()

        def remember(raw):
            if raw:
                values.add(str(raw))
                values.add(decrypt_secret_text(raw))
            return raw

        for task in self.config.tasks:
            transform_option_tree(
                task.task_option, self.interface.get("option"), remember
            )
        return tuple(sorted(filter(None, values), key=len, reverse=True))


def _read(
    repo: JsonConfigRepository,
    root: Path,
    config_id: str,
    leases: ExitStack,
    *,
    assign_ids=False,
):
    try:
        settings = CoreSettings.read(root)
        config = repo.get(config_id)
        if assign_ids:
            config = repo.assign_task_ids(config)
    except (ConfigLoadError, TypeError, ValueError) as exc:
        raise CoreError("INVALID_CONFIG") from exc
    try:
        bundle = repo.bundle_dir(config, root)
        leases.enter_context(bundle_lock(bundle))
        path = interface_path(bundle)
        doc = InterfaceDocument(path, settings.language)
        ConfigDefaults.prepare_config(config, doc.get_interface())
        return settings, config, path.parent, doc.get_interface()
    except ConfigBusy as exc:
        raise CoreError("BUNDLE_BUSY") from exc
    except (OSError, ConfigLoadError, ValueError, KeyError, TypeError) as exc:
        raise CoreError("INVALID_INTERFACE") from exc


def read_device(
    repo: JsonConfigRepository, root: Path, config_id: str, leases: ExitStack
):
    settings, config, bundle, interface = _read(repo, root, config_id, leases)
    return settings, resolve_device(config, interface, bundle)


def read_inputs(
    repo: JsonConfigRepository,
    root: Path,
    config_id: str,
    mode: RunMode = RunMode(),
    *,
    assign_ids=False,
    leases: ExitStack | None = None,
) -> RunInputs:
    with ExitStack() as local:
        settings, config, bundle, interface = _read(
            repo, root, config_id, leases or local, assign_ids=assign_ids
        )
        if config._missing_task_ids:
            raise CoreError(
                "INVALID_TASK_ID",
                "Open this configuration in the desktop app to assign task IDs",
            )
        language = settings.language
        translations = I18nService(language)
        translations.set_translations(
            language, DEFAULT_BUILTIN_TRANSLATIONS.get(language, {})
        )
        translations.load_translations_from_interface(interface, bundle)
        builtins = BuiltinTaskLoader(i18n_service=translations)
        effective = build_effective_interface(interface, builtins)
        return RunInputs(config, bundle, settings, effective, builtins)


def save_device(
    config: ConfigItem, bundle: str, spec: DeviceSpec, detected: dict
) -> bool:
    """Only accept discovered fields for the still-selected, unedited device."""
    if config.bundle != bundle:
        return False
    task = next((t for t in config.tasks if t.item_id == _CONTROLLER_), None)
    name = spec.controller["name"]
    if not task or selection_name(task.task_option.get("controller_type")) != name:
        return False
    previous = spec.settings.get(name, {})
    latest = task.task_option.get(name, {})
    if not isinstance(latest, dict):
        return False
    # Never combine an edited target with the PID/handle of the old one.
    if any(latest.get(key) != previous.get(key) for key in detected):
        return False
    changes = {k: v for k, v in detected.items() if latest.get(k) != v}
    if not changes:
        return False
    task.task_option[name] = {**latest, **changes}
    return True


def save_success(
    config: ConfigItem, bundle: str, prepared: PreparedTask, when: datetime
) -> bool:
    """No stale task replacement, no automatic undo of user resets or deletions."""
    if config.bundle != bundle:
        return False
    original = prepared.task
    task = next((t for t in config.tasks if t.item_id == original.item_id), None)
    if (
        task is None
        or task.name != original.name
        or task.task_source != original.task_source
    ):
        return False
    options = task.task_option
    migrate_task_state(options, options.get("_speedrun_config"))
    latest = get_task_run_rule_state(task)
    if latest != get_task_run_rule_state(original):
        return False
    options[STATE_KEY] = append_success(latest, when)
    return True
