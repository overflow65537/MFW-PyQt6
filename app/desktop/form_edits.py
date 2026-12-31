"""Per-configuration unsaved inputs. This object outlives individual editor bindings."""

from copy import deepcopy
from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication

from app.common.constants import _CONTROLLER_, _PRETASK_, _RESOURCE_, POST_ACTION
from app.desktop.contracts import EditorTarget, FormField, FormTarget
from app.desktop.controller_fields import BOOLEAN_FIELDS, METHODS, profile_for
from app.desktop.option_fields import InvalidField, InvalidInput, patch_value
from app.desktop.option_service import OptionService
from app.utils.logger import logger


@dataclass(frozen=True, slots=True)
class _Address:
    config_id: str
    task_id: str
    field: FormField
    controller: str = ""
    resource: str = ""

    @classmethod
    def for_form(cls, target: FormTarget, field: FormField):
        return cls(
            target.editor.config_id,
            target.task_id,
            field,
            target.controller if field.area in ("controller", "device") else "",
            target.resource if field.area == "resource" else "",
        )


class FormEdits:
    def __init__(self, service: OptionService):
        self.service = service
        # Values never appear in a public state dump, signal payload or log.
        self._drafts: dict[_Address, str] = {}

    @property
    def binding(self) -> FormTarget:
        service = self.service
        return FormTarget(
            service.task_service.config_service.target,
            service.current_task_id or "",
            service.selection,
            service.get_current_controller_name(),
            service.get_current_resource_name(),
        )

    @property
    def pending(self):
        return bool(self._drafts)

    def forget(self, config_id, task_id=None):
        for key in list(self._drafts):
            if key.config_id == config_id and (
                task_id is None or key.task_id == task_id
            ):
                del self._drafts[key]

    def _tree(self, key):
        service = self.service
        task = service.task_service.get_task(key.task_id)
        if task is None or (not task.is_base_task() and task.is_hidden):
            raise InvalidField
        area = key.field.area
        if key.controller and key.controller != service.get_current_controller_name():
            raise InvalidField
        if key.resource and key.resource != service.get_current_resource_name():
            raise InvalidField
        if area == "task" and not task.is_base_task():
            schema = service.get_form_structure_by_task_name(
                task.name, service.task_service.interface
            )
            return schema or {}, task.task_option
        if area == "setting" and key.task_id == _RESOURCE_:
            return service.get_setting_form_structure(), task.task_option.get(
                "setting_options", {}
            )
        if area == "pretask" and key.task_id == _PRETASK_:
            return service.pretask_form(), service.pretask_values(task.task_option)
        if (area, key.task_id) in (
            ("resource", _RESOURCE_),
            ("controller", _CONTROLLER_),
        ):
            schema = service.scoped_form(area)
            saved = task.task_option.get(area + "_options", {})
            if area == "resource":
                saved = {**{k: task.task_option[k] for k in schema if k in task.task_option}, **saved}
            return schema, saved
        raise InvalidField

    def values(self, target, area="task", saved=None):
        """Return an isolated display copy, restoring only still-applicable inputs."""
        if target != self.binding:
            return {}
        values = self.service.get_options() if saved is None else deepcopy(saved)
        for key, text in self._drafts.items():
            if key.field.area != area or key != _Address.for_form(target, key.field):
                continue
            if area in ("action", "rule", "device", "agent"):
                values[key.field.path[0]] = text
                continue
            try:
                schema, _ = self._tree(key)
                values.update(
                    patch_value(schema, values, key.field, text, display=True)
                )
            except InvalidField:
                continue
        return values

    def _controller(self, key, value):
        service = self.service
        (name,) = key.field.path
        if key.field.area == "agent":
            if name == "agent_timeout":
                if not str(value).strip() or not -1 <= int(value) <= 2147483647:
                    raise InvalidInput
                value = int(value)
            elif name == "gpu":
                if type(value) is not int or value < -2:
                    raise InvalidField
            elif name == "custom":
                if not isinstance(value, str):
                    raise InvalidField
            elif name != "agent_embedded" or not isinstance(value, bool):
                raise InvalidField
            return service.update_controller_options({name: value})

        if (
            not key.controller
            or key.controller != service.get_current_controller_name()
        ):
            raise InvalidField
        info = next(
            (
                v
                for v in service.task_service.interface.get("controller", ())
                if v["name"] == key.controller
            ),
            None,
        )
        if not info:
            raise InvalidField
        profile = profile_for(info)
        if name not in profile.fields + profile.advanced:
            raise InvalidField
        if name in BOOLEAN_FIELDS:
            if not isinstance(value, bool):
                raise InvalidField
        elif name in METHODS:
            if type(value) is not int or value not in METHODS[name].values():
                raise InvalidField
        elif not isinstance(value, str):
            raise InvalidField
        elif name.endswith("_wait_time") and (
            not value.isdecimal() or int(value) > 2147483647
        ):
            raise InvalidInput
        elif name == "config" and value:
            import jsonc

            if not isinstance(jsonc.loads(value), dict):
                raise InvalidInput
        return service.update_controller_field(
            key.controller, profile.kind, name, value
        )

    def _write(self, key, value):
        service = self.service
        if key.task_id == _CONTROLLER_ and key.field.area in ("agent", "device"):
            return self._controller(key, value)
        if (
            key.field.area == "action"
            and key.task_id == POST_ACTION
            and len(key.field.path) == 1
        ):
            return service.change_post_action(key.field.path[0], value)
        if key.field.area == "rule" and key.field.path == ("expression",):
            return service.save_expression(key.task_id, value)
        schema, saved = self._tree(key)
        patch = patch_value(schema, saved, key.field, value)
        area = key.field.area
        if area == "setting":
            return service.update_setting_options(patch)
        if area == "resource":
            return service.update_resource_options(patch, list(schema))
        if area == "controller":
            return service.update_controller_options(
                {"controller_options": {**saved, **patch}}
            )
        return service.save_task_options(key.task_id, patch)

    def _attempt(self, key, value):
        try:
            return self._write(key, value)
        except InvalidField:
            return None
        except InvalidInput:
            return False
        except Exception as exc:  # noqa: BLE001 - isolate failing storage/validators, never log inputs
            logger.warning("Option write failed (%s)", type(exc).__name__)
            return False

    def _notify(self, key):
        message = QCoreApplication.translate(
            "FormEdits", "Could not save {0}. Check this field before starting."
        )
        self.service.signal_bus.editor_error.emit(message.format(key.field.label))

    def command(self, target: FormTarget, field: str, command, *args):
        """Apply a non-text command only to the mounted form."""
        configs = self.service.task_service.config_service
        if (
            self.binding != target
            or not target.task_id
            or not configs.accepts(target.editor)
        ):
            return False
        try:
            if command(*args):
                return True
        except Exception as exc:  # noqa: BLE001 - the form restores its last committed choice
            logger.warning("Option command failed (%s)", type(exc).__name__)
        self._notify(_Address.for_form(target, FormField((field,))))
        return False

    def edit(self, target: FormTarget, field: FormField, value):
        key = _Address.for_form(target, field)
        configs = self.service.task_service.config_service
        current = target == self.binding
        saved = current and configs.accepts(target.editor) and self._attempt(key, value)
        if saved:
            self._drafts.pop(key, None)
            return True
        if not current:
            # A delayed callback must not resurrect drafts for deleted records.
            try:
                original = configs.get_config(key.config_id)
            except (RuntimeError, OSError, ValueError):
                original = None
            if not original or not any(
                task.item_id == key.task_id for task in original.tasks
            ):
                return False
        first = key not in self._drafts
        if (
            saved is not None
            and field.kind in ("input", "inputs")
            and isinstance(value, str)
            and (first or current)
        ):
            self._drafts[key] = value
        if first:
            self._notify(key)
        return False

    def flush(self, target: EditorTarget) -> bool:
        """Retry with the task's own schema. Never switch the visible selection."""
        for key, text in list(self._drafts.items()):
            if key.config_id != target.config_id:
                continue
            configs = self.service.task_service.config_service
            if not configs.accepts(target) or not self._attempt(key, text):
                self._notify(key)
                return False
            self._drafts.pop(key, None)
        return True
