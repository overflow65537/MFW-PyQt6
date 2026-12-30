"""File storage shared by the desktop, CLI and standalone runs."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4
from typing import Any, Callable
import os
import shutil

import jsonc

from app.common.constants import (
    POST_ACTION,
    _CONTROLLER_,
    _PRETASK_,
    _RESOURCE_,
    _SETTING_,
)
from app.core.item import ConfigItem, TaskItem
from .locks import execution_lock, validate_id, write_lock

Json = dict[str, Any]


class ConfigLoadError(RuntimeError):
    """Raised when a persisted configuration file cannot be decoded or read."""

    def __init__(self, path: Path, cause: Exception) -> None:
        self.path = path
        self.cause = cause
        super().__init__(f"无法读取配置文件 {path}: {cause}")


def merge_edits(old, edited, current, key=""):
    """Apply only changes owned by this edit to the latest on-disk version."""
    if old == edited:
        return current
    if current == old:
        return edited
    if all(isinstance(v, dict) for v in (old, edited, current)):
        result = dict(current)
        for name in old.keys() - edited.keys():
            result.pop(name, None)
        for name, value in edited.items():
            if name not in old:
                if isinstance(value, dict) and isinstance(current.get(name), dict):
                    result[name] = merge_edits({}, value, current[name], name)
                else:
                    result[name] = value
            elif name in current:
                result[name] = merge_edits(old[name], value, current[name], name)
            elif value != old[name]:
                # An older file may omit a field whose default is in the model.
                result[name] = value
        return result
    if key == "config_list":
        removed = set(old) - set(edited)
        return [x for x in current if x not in removed] + [
            x for x in edited if x not in old and x not in current
        ]
    if key == "tasks" and all(isinstance(v, list) for v in (old, edited, current)):
        before = {t["item_id"]: t for t in old}
        after = {t["item_id"]: t for t in edited}
        latest = {}
        for index, task in enumerate(current):
            tid = task.get("item_id")
            if not tid and index < len(old) and old[index]["name"] == task.get("name"):
                tid = old[index]["item_id"]
                task = {**task, "item_id": tid}
            if not tid or tid in latest:
                raise ValueError("Missing or duplicate task ID")
            latest[tid] = task

        if list(before) == list(after):
            # Only fields changed. Preserve concurrent insertions and reordering.
            order = list(latest)
        else:
            order = [t for t in after if t not in before or t in latest]
            # Keep concurrent additions next to their on-disk predecessor.
            previous = None
            for tid in latest:
                if tid not in before and tid not in after:
                    index = order.index(previous) + 1 if previous in order else 0
                    order.insert(index, tid)
                if tid in order:
                    previous = tid

        return [
            merge_edits(before[t], after[t], latest[t])
            if t in before
            else after[t]
            if t in after
            else latest[t]
            for t in order
        ]
    return edited


class JsonConfigRepository:
    """A handle to storage. Opening one does not create a desktop configuration."""

    def __init__(
        self, main_config_path: Path, configs_dir: Path, interface: Json | None = None
    ):
        self.main_config_path = Path(main_config_path).resolve()
        self.configs_dir = Path(configs_dir).resolve()
        self.interface = interface or {}

    @classmethod
    def at(cls, workdir: Path | str) -> JsonConfigRepository:
        folder = Path(workdir).resolve() / "config"
        return cls(folder / "multi_config.json", folder / "configs")

    def execution(self, config_id: str):
        return execution_lock(self.configs_dir, config_id)

    def config_path(self, config_id: str) -> Path:
        return self.configs_dir / f"{validate_id(config_id)}.json"

    @staticmethod
    def _load_json(path: Path) -> Json:
        try:
            with path.open("r", encoding="utf-8") as handle:
                data = jsonc.load(handle)
                if not isinstance(data, dict):
                    raise ValueError("Expected a JSON object")
                return data
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise ConfigLoadError(path, exc) from exc

    def load_main_config(self) -> Json:
        """加载主配置。"""
        return self._load_json(self.main_config_path)

    @staticmethod
    def _save_json(path: Path, data: Json) -> bool:
        """写完同目录临时文件再替换，序列化和落盘失败时保留原文件。"""
        temporary = None
        try:
            with NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
                jsonc.dump(data, handle, indent=4, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            temporary.replace(path)
            return True
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def save_main_config(
        self,
        config_data: Json,
        *,
        original: Json | None = None,
        require_unchanged: bool = False,
    ) -> bool:
        """A prepared editor can only commit against the exact index it read."""
        with write_lock(self.main_config_path):
            if require_unchanged:
                if original is None or original != self.load_main_config():
                    return False
            elif original is not None:
                config_data = merge_edits(
                    original, config_data, self.load_main_config()
                )
            return self._save_json(self.main_config_path, config_data)

    def load_config(self, config_id: str) -> Json:
        return self._load_json(self.config_path(config_id))

    def save_config(
        self,
        config_id: str,
        config_data: Json,
        *,
        original: Json | None = None,
        return_snapshot: bool = False,
    ) -> bool | ConfigItem:
        """Optionally return the exact merged revision committed under this lock.

        Ordinary writers keep the boolean result. Editors need their own copy
        and must not pick up another writer's changes from a later disk read.
        """
        path = self.config_path(config_id)
        with write_lock(path):
            if original is not None:
                config_data = merge_edits(original, config_data, self._load_json(path))
            result = self._decode(config_id, deepcopy(config_data)) if return_snapshot else True
            return result if self._save_json(path, config_data) else False

    def delete_config(self, config_id: str) -> bool:
        path = self.config_path(config_id)
        with write_lock(path):
            path.unlink()
        return True

    def list_configs(self) -> list[str]:
        if not self.main_config_path.exists():
            return []
        ids = self.load_main_config().get("config_list", [])
        if not isinstance(ids, list):
            raise ValueError("Expected a list of configuration IDs")
        return [validate_id(i) for i in ids]

    def get(self, config_id: str) -> ConfigItem:
        try:
            return self._decode(config_id, self.load_config(config_id))
        except ValueError as exc:
            raise ConfigLoadError(self.config_path(config_id), exc) from exc

    def assign_task_ids(self, config: ConfigItem) -> ConfigItem:
        """Desktop migration only. Recheck under the write lock before assigning IDs."""
        if not config._missing_task_ids:
            return config
        path = self.config_path(config.item_id)
        with write_lock(path):
            raw = self._load_json(path)
            current = self._decode(config.item_id, raw)
            if not current._missing_task_ids:
                return current
            base = {_PRETASK_, _CONTROLLER_, _RESOURCE_, _SETTING_, POST_ACTION}
            for task in raw["tasks"]:
                if not task.get("item_id"):
                    name = task.get("name")
                    task["item_id"] = name if name in base else TaskItem.generate_id()
            current = self._decode(config.item_id, raw)
            self._save_json(path, raw)
            return current

    def replace_broken(self, replacement: ConfigItem) -> Path | None:
        """Back up and replace only a still-invalid, unclaimed configuration."""
        config_id = replacement.item_id
        path = self.config_path(config_id)
        with self.execution(config_id), write_lock(path):
            if config_id not in self.list_configs() or path.is_symlink():
                raise ValueError("Cannot recover an unlisted or linked configuration")
            try:
                self.get(config_id)
            except ConfigLoadError as error:
                if not isinstance(error.cause, ValueError):
                    raise
            else:
                # Another writer has already repaired it.
                return None
            backup = path.with_suffix(f".broken.{uuid4().hex}.json")
            shutil.copy2(path, backup)
            self._save_json(path, replacement.to_dict())
            return backup

    @staticmethod
    def _decode(config_id: str, data: Json) -> ConfigItem:
        if data.get("item_id") and data["item_id"] != config_id:
            raise ValueError("Configuration ID does not match its file")
        tasks = data.get("tasks", [])
        if not isinstance(tasks, list) or any(
            not isinstance(task, dict)
            or not isinstance(task.get("task_option", {}), dict)
            for task in tasks
        ):
            raise ValueError("Invalid task list")
        config = ConfigItem.from_dict({**data, "item_id": config_id})
        config._missing_task_ids = any(not task.get("item_id") for task in tasks)
        config._original = deepcopy(config.to_dict())
        return config

    def update(self, config_id: str, change: Callable[[ConfigItem], bool]) -> bool:
        """Read-modify-write under the same short lock used by the editor."""
        path = self.config_path(config_id)
        with write_lock(path):
            raw = self._load_json(path)
            config = self._decode(config_id, deepcopy(raw))
            if not change(config):
                return False
            # Only patch changed fields. The editor may own fields unknown to Core.
            updated = merge_edits(config._original, config.to_dict(), raw)
            return self._save_json(path, updated)

    def bundle_dir(self, config: ConfigItem, workdir: Path) -> Path:
        index = self.load_main_config()
        ids = index.get("config_list", [])
        if not isinstance(ids, list) or config.item_id not in ids:
            raise FileNotFoundError(config.item_id)
        entry = index.get("bundle", {}).get(config.bundle)
        if not isinstance(entry, dict) or not entry.get("path"):
            raise FileNotFoundError(f"Bundle {config.bundle!r} not found")
        return (workdir / entry["path"]).resolve()
