"""Configuration row data and selection are independent of QListWidget indices."""

from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ConfigRow:
    item_id: str
    name: str
    icon: str | None
    phase: str


class ConfigListViewModel:
    def __init__(self, configs, *, activate, state, add, remove):
        self.configs = configs
        self._activate = activate
        self._state = state
        self._add = add
        self._remove = remove

    @property
    def current(self):
        return self.configs.current_config_id

    def rows(self):
        return [self.row(s["item_id"], s["name"]) for s in self.configs.list_configs()]

    def row(self, key, name):
        return ConfigRow(key, name, self.configs.icon(key), self._state(key))

    def select(self, key, permissions):
        if self.current == key:
            return True
        if permissions is not None and not permissions.can_select(key):
            return False
        return self._activate(key)

    @staticmethod
    def choices(pairs):
        counts = Counter(label for _, label in pairs)
        return [
            (key, f"{label} ({key})" if counts[label] > 1 else label)
            for key, label in pairs
        ]

    def bundles(self):
        pairs = []
        for key in self.configs.list_bundles():
            info = self.configs.get_bundle(key)
            pairs.append((key, str(info.get("name") or key)))
        return self.choices(pairs)

    def add(self, target, template, name, preset, shared_tasks):
        return self._add(target, template, name, preset, shared_tasks)

    def rename(self, key, name):
        name = name.strip()
        if not name or not self.configs.rename_config(key, name):
            return None
        return self.row(key, name)

    def delete(self, key):
        return self._remove(key)

    def share(self, key):
        return self.configs.share(key)
