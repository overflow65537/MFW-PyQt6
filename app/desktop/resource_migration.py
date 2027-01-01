"""Crash-safe migration from an embedded resource tree to a named bundle."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from app.core.config.locks import bundle_lock, validate_id, write_lock
from app.core.config.repository import JsonConfigRepository
from app.utils.logger import logger


class MigrationError(RuntimeError):
    """No files changed or the original state was restored."""


class RecoveryRequired(MigrationError):
    """An unresolved migration must be recovered before loading the index."""


_RESERVED = {
    "bundle",
    "release_notes",
    "update",
    "config",
    "debug",
    "file_list.txt",
    "mfwupdater",
    "mfwupdater1",
    "mfw_updater",
    "mfw_updater1",
    "mfw_updater1.exe",
    "mfw.exe",
    "mfw",
    "mfw.app",
    "__pycache__",
    "backup",
    "hotfix",
    "app",
    "build",
    "tests",
    "tools",
    "deploy",
    "docs",
    "main.py",
    "logs",
}

# Older installations and source checkouts may have no distribution manifest.
# Only move known resource folders or files named by the interface in that case.
_RESOURCES = {
    "interface.json",
    "interface.jsonc",
    "cfa_setting.json",
    "update_flag.txt",
    "agent",
    "resource",
    "i18n",
    "tasks",
    "options",
    "assets",
    "model",
    "dashboard.png",
    "dashboard.jpg",
}


def _resource_names(interface: dict):
    names = set(_RESOURCES)

    def add(value):
        if isinstance(value, list):
            for item in value:
                add(item)
        elif isinstance(value, str):
            path = Path(value)
            if path.parts and not path.is_absolute() and ".." not in path.parts:
                names.add(path.parts[0].lower())

    for key in ("icon", "license", "import", "image", "welcome", "description"):
        add(interface.get(key))
    agents = interface.get("agent") or []
    for agent in agents if isinstance(agents, list) else [agents]:
        if isinstance(agent, dict):
            add(agent.get("child_exec"))
            for arg in agent.get("child_args") or []:
                if isinstance(arg, str) and arg.startswith("./"):
                    add(arg)
    for value in (interface.get("languages") or {}).values():
        add(value)
    for resource in interface.get("resource", []):
        add(resource.get("path"))
    for controller in interface.get("controller", []):
        add(controller.get("attach_resource_path"))
    return names


def find_interface(directory):
    return next(
        (
            directory / name
            for name in ("interface.jsonc", "interface.json")
            if (directory / name).is_file()
        ),
        None,
    )


def validated_bundle_name(value) -> str:
    try:
        value = validate_id(value)
        if value != value.strip():
            raise ValueError
    except ValueError as exc:
        raise MigrationError(f"Invalid bundle name: {value!r}") from exc
    return value


def _child(parent, relative):
    path = parent / relative
    if (
        not Path(relative).parts
        or Path(relative).anchor
        or ".." in Path(relative).parts
        or path.resolve() == parent
        or not path.resolve().is_relative_to(parent)
        or path.resolve() != path.absolute()
    ):
        raise MigrationError(f"Invalid migration path: {relative}")
    return path


def moved_entries(root: Path, interface: dict, index: dict) -> list[str]:
    """Keep nested program files even in directories shared with a resource."""
    manifest = root / "file_list.txt"
    protected = set()
    if manifest.exists():
        for line in manifest.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            item = (root / line).resolve()
            if item.is_relative_to(root):
                protected.add(item)
        if not protected:
            raise MigrationError(f"Empty distribution manifest: {manifest}")
    packaged = bool(protected)
    for bundle in index.get("bundle", {}).values():
        directory = (root / (bundle.get("path") or ".")).resolve()
        if directory != root and directory.is_relative_to(root) and directory.exists():
            protected.add(directory)
    mixed = {ancestor for item in protected for ancestor in item.parents}

    def visit(path):
        if path in protected:
            return
        _child(root, path.relative_to(root))
        if path in mixed and path.is_dir():
            for child in sorted(path.iterdir()):
                yield from visit(child)
        else:
            yield path.relative_to(root).as_posix()

    resources = _resource_names(interface)
    result = []
    for path in sorted(root.iterdir()):
        name = path.name.lower()
        if name in _RESERVED or name.startswith("."):
            continue
        if name not in resources and (
            not packaged or path.suffix.lower() in {".exe", ".dll"}
        ):
            continue
        result.extend(visit(path))
    if not any(
        name.lower() in {"interface.json", "interface.jsonc"} for name in result
    ):
        raise MigrationError(f"Interface excluded by {manifest}")
    return result


def migrated_index(original, root, name, destination):
    candidate = deepcopy(original)
    bundles = candidate.setdefault("bundle", {})
    if not isinstance(bundles, dict):
        raise MigrationError("Invalid bundle index")
    relative = "./" + destination.relative_to(root).as_posix()
    for key, entry in bundles.items():
        directory = (root / (entry.get("path") or ".")).resolve()
        if (
            key == name
            and directory not in (root, destination)
            and find_interface(directory)
        ):
            raise MigrationError(f"Bundle already exists: {directory}")
        if directory == root:
            entry["path"] = relative
    bundles.setdefault(name, {"name": name})["path"] = relative
    return candidate


class ResourceMigration:
    """A journal and same-volume renames protect each tree without a full copy."""

    def __init__(self, repo: JsonConfigRepository):
        self.repo = repo
        self.index = repo.main_config_path
        self.root = self.index.parent.parent
        self.work = _child(self.index.parent, ".resource-migration")
        self.journal = _child(self.work, "manifest.json")
        self.backup = _child(self.work, "files")

    @property
    def embedded(self):
        return find_interface(self.root) is not None

    def destination(self, name):
        return _child(self.root, Path("bundle") / validated_bundle_name(name))

    def _save(self, record, phase):
        record["phase"] = phase
        if not self.repo._save_json(self.journal, record):
            raise OSError(self.journal)

    def _clear(self):
        self.journal.unlink(missing_ok=True)
        try:
            self.work.rmdir()
        except OSError:
            logger.debug("迁移目录中有保留文件: %s", self.work)

    def _restore(self, record, target):
        current = self.repo.load_main_config()
        if current not in (record["original"], record["candidate"]):
            raise MigrationError("The configuration index changed during migration")
        items = record["items"]
        if not items or not isinstance(items, list):
            raise MigrationError("Missing migration inventory")
        moves = []
        for entry in reversed(items):
            if (
                not isinstance(entry, str)
                or not Path(entry).parts
                or Path(entry).parts[0].lower() in _RESERVED
                or entry.startswith(".")
            ):
                raise MigrationError("Invalid migration inventory")
            original = _child(self.root, entry)
            backup = _child(self.backup, entry)
            installed = _child(target, entry)
            paths = [path for path in (original, backup, installed) if path.exists()]
            if len(paths) != 1:
                raise MigrationError(f"Conflicting or missing file: {original}")
            if paths[0] != original:
                moves.append((paths[0], original))
        for path, original in moves:
            original.parent.mkdir(parents=True, exist_ok=True)
            path.rename(original)
        # Prune only verified empty directories that we created ourselves.
        for directory in (self.backup, target):
            for entry in items:
                parent = (directory / entry).parent
                while parent != directory:
                    if parent.exists():
                        try:
                            parent.rmdir()
                        except OSError:
                            break
                    parent = parent.parent
            if directory.exists() and (
                directory == self.backup or not record["existing"]
            ):
                directory.rmdir()
        if record["existing"]:
            target.mkdir(parents=True, exist_ok=True)
        if current != record["original"] and not self.repo._save_json(
            self.index, record["original"]
        ):
            raise OSError(self.index)

    def recover(self, enabled: bool):
        """Runs before interface discovery can 'repair' a partially moved bundle."""
        if not self.journal.exists():
            if self.backup.exists():
                raise RecoveryRequired(
                    f"Missing migration manifest. Check {self.backup}"
                )
            return
        try:
            record = self.repo._load_json(self.journal)
            target = self.destination(record["bundle"])
            with (
                bundle_lock(self.root, update=True),
                bundle_lock(target, update=True),
                write_lock(self.index),
            ):
                if not (
                    record["phase"] == "ready"
                    and enabled
                    and find_interface(target)
                    and self.repo.load_main_config() == record["candidate"]
                    and all(_child(target, item).exists() for item in record["items"])
                ):
                    self._restore(record, target)
                self._clear()
        except Exception as exc:
            raise RecoveryRequired(
                f"Cannot recover resource migration. Check {self.journal}: {exc}"
            ) from exc

    def run(self, *, active_directory, reload, enable):
        if self.journal.exists():
            raise RecoveryRequired(f"Unfinished resource migration: {self.journal}")
        source = find_interface(self.root)
        if not source:
            # Independent bundles require no moves but may still be in use by CLI.
            with bundle_lock(active_directory, update=True):
                enable()
            return
        with bundle_lock(self.root, update=True):
            data = self.repo._load_json(source)
            name = validated_bundle_name(data.get("name"))
            target = self.destination(name)
            with bundle_lock(target, update=True), write_lock(self.index):
                if target.exists() and (not target.is_dir() or any(target.iterdir())):
                    raise MigrationError(f"Bundle destination is not empty: {target}")
                original = self.repo.load_main_config()
                items = moved_entries(self.root, data, original)
                candidate = migrated_index(original, self.root, name, target)
                record = {
                    "bundle": name,
                    "existing": target.exists(),
                    "items": items,
                    "original": original,
                    "candidate": candidate,
                    "completed": [],
                }
                self.work.mkdir(exist_ok=True)
                if self.backup.exists():
                    raise RecoveryRequired(f"Backup already exists: {self.backup}")
                activated = False
                try:
                    self._save(record, "prepared")
                    for entry in items:
                        backup = _child(self.backup, entry)
                        backup.parent.mkdir(parents=True, exist_ok=True)
                        _child(self.root, entry).rename(backup)
                        record["completed"].append(entry)
                        self._save(record, "staging")
                    target.parent.mkdir(exist_ok=True)
                    if record["existing"]:
                        target.rmdir()
                    self.backup.rename(target)
                    self._save(record, "moved")
                    if not self.repo._save_json(self.index, candidate):
                        raise OSError(self.index)
                    self._save(record, "indexed")
                    path = find_interface(target)
                    if not path:
                        raise FileNotFoundError(f"Missing Interface in {target}")
                    reload(path)
                    activated = True
                    self._save(record, "ready")
                    enable()
                except Exception:
                    try:
                        self._restore(record, target)
                        reload(source if activated else None)
                        self._clear()
                    except Exception as exc:
                        raise RecoveryRequired(
                            f"Restore incomplete. Check {self.journal}, {self.backup} and {target}: {exc}"
                        ) from exc
                    raise
                try:
                    self._clear()
                except OSError:
                    # The durable mode and complete journal agree. Retry on next launch.
                    logger.exception("迁移已完成，清单将在下次启动清理")
