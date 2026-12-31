"""Project PI declarations onto the form widget vocabulary. No Qt or I/O."""

from dataclasses import dataclass

from app.core.utils.active_options import is_applicable
from app.core.utils.option_values import branch_key, default_selection, option_names


def _display(spec: dict, name: str) -> dict:
    return {
        "name": name,
        "label": spec.get("label") or spec.get("name") or name,
        **{key: spec[key] for key in ("icon", "description") if spec.get(key)},
    }


@dataclass(frozen=True, slots=True)
class OptionForms:
    interface: dict
    controller: str
    resource: str

    def fields(self, names, path: tuple[str, ...] = ()) -> dict:
        definitions = self.interface.get("option", {})
        return {
            name: self.field(name, definitions[name], path)
            for name in option_names(names)
            if name not in path
            and isinstance(definitions.get(name), dict)
            and is_applicable(definitions[name], self.controller, self.resource)
        }

    def field(self, name: str, spec: dict, path: tuple[str, ...] = ()) -> dict:
        field = _display(spec, name)
        kind = str(spec.get("type") or "select").lower()
        if kind == "input":
            # Keep both existing field kinds for drafts recorded by older forms.
            field["type"] = "inputs" if spec.get("label") else "input"
            inherited = {k: spec[k] for k in ("verify", "pattern_msg") if k in spec}
            field["inputs"] = [{**inherited, **part} for part in spec.get("inputs", [])]
            for part in field["inputs"]:
                if part.get("password"):
                    part.pop("default", None)
            return field
        if kind == "hotkey":
            field.update(
                type=kind, hotkeys=[dict(part) for part in spec.get("hotkeys", [])]
            )
            return field

        field["type"] = kind if kind in ("switch", "checkbox") else "combobox"
        cases = spec.get("cases", [])
        field["options"] = []
        for case in cases:
            key = branch_key(spec, case["name"])
            field["options"].append(_display(case, key))
            children = list(self.fields(case.get("option"), (*path, name)).values())
            if children:
                field.setdefault("children", {})[key] = (
                    children[0] if len(children) == 1 else children
                )
        default = default_selection(spec)
        if kind == "checkbox":
            field["default_case"] = default
            field.update({k: spec[k] for k in ("min_count", "max_count") if k in spec})
        elif cases:
            field["default_case"] = branch_key(spec, default)
        return field

    def scoped(self, area: str) -> dict:
        selected = self.controller if area == "controller" else self.resource
        for item in self.interface.get(area, []):
            if item.get("name") == selected:
                return self.fields(item.get("option"))
        return {}

    def task(self, name: str) -> dict | None:
        for task in self.interface.get("task", []):
            if task.get("name") == name:
                form = self.fields(task.get("option"))
                if task.get("description"):
                    form["description"] = task["description"]
                return form or None
        return None

    def settings(self) -> dict:
        form = {"type": "setting", "sections": []}
        sections = list(self.interface.get("setting", []))
        if self.interface.get("global_option"):
            sections.insert(
                0, {"name": "global_option", "option": self.interface["global_option"]}
            )
        for section in sections:
            fields = self.fields(section.get("option"))
            keys = [key for key in fields if key not in form]
            if keys:
                form.update({key: fields[key] for key in keys})
                form["sections"].append(
                    {
                        **_display(section, section.get("name", "")),
                        "option": keys,
                        "default_expand": section.get("default_expand", True),
                    }
                )
        return form

    def pretasks(self) -> dict:
        entries = []
        for index, item in enumerate(self.interface.get("pretask", [])):
            if not is_applicable(item, self.controller, self.resource):
                continue
            entries.append(
                {
                    **_display(item, item.get("name") or item.get("exec", "")),
                    "index": index,
                    "options": {
                        f"entry_{index}_{name}": field
                        for name, field in self.fields(item.get("option")).items()
                    },
                }
            )
        return {"type": "pretask", "entries": entries}
