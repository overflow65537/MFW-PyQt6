"""Resource identities, import and confirmed removal, independent of the widget tree."""

from __future__ import annotations

import asyncio
import shutil
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QObject, Signal

from app.common.config import cfg
from app.core.config.locks import ConfigBusy, bundle_lock
from app.core.config.repository import ConfigLoadError, JsonConfigRepository
from app.desktop.interface_manager import InterfaceManager
from app.desktop.resource_migration import find_interface, validated_bundle_name
from app.utils.logger import logger


class BundleError(RuntimeError):
    """The requested change could not be committed."""


@dataclass(frozen=True, slots=True)
class BundleInfo:
    key: str
    title: str
    directory: Path
    interface: dict

    @property
    def version(self):
        return str(self.interface.get("version") or "")

    @property
    def icon(self):
        name = self.interface.get("icon")
        if name and isinstance(name, str):
            path = self.directory / name
            if path.is_file():
                return str(path)
        return None


@dataclass(frozen=True, slots=True)
class BundleRemoval:
    key: str
    title: str
    directory: Path
    related: tuple[tuple[str, str], ...]


def repair_paths(repo: JsonConfigRepository):
    """Only a unique matching Interface may repair an existing index entry."""
    root = repo.main_config_path.parent.parent
    base = root / "bundle"
    if not repo.main_config_path.exists() or not base.is_dir():
        return
    original = repo.load_main_config()
    candidate = deepcopy(original)
    identities = None
    for key, item in candidate.get("bundle", {}).items():
        directory = (root / (item.get("path") or ".")).resolve()
        if find_interface(directory):
            continue
        if identities is None:
            identities = {}
            for folder in sorted(base.iterdir()):
                if folder.name.startswith(".") or folder.resolve() != folder.absolute():
                    continue
                path = find_interface(folder)
                if path:
                    try:
                        identity = repo._load_json(path).get("name")
                        if isinstance(identity, str) and identity.strip():
                            identities.setdefault(identity.strip(), []).append(folder)
                    except ConfigLoadError:
                        logger.warning("无法读取资源包 %s", path)
        matches = identities.get(key, ())
        if len(matches) == 1:
            item["path"] = "./" + matches[0].relative_to(root).as_posix()
    if candidate != original and not repo.save_main_config(
        candidate, original=original, require_unchanged=True
    ):
        # If another writer corrected the paths, startup will read its fresh
        # index next. Never replace that correction with an earlier scan.
        if repo.load_main_config() == original:
            raise OSError(repo.main_config_path)
        logger.warning("Skipped path repair because the configuration index changed")


class BundleCatalog(QObject):
    changed = Signal()
    import_finished = Signal(str, str, str)

    def __init__(self, configs, interface, instances, updates, migration, retire):
        super().__init__()
        self.configs = configs
        self.interface = interface
        self.instances = instances
        self.updates = updates
        self.migration = migration
        self.retire = retire
        self._job = None
        self._cancel = Event()
        self._token = ""
        self._closing = False

    @property
    def enabled(self):
        return bool(cfg.get(cfg.multi_resource_adaptation))

    @property
    def importing(self):
        return bool(self._token)

    def get(self, key):
        item = self.configs.get_bundle(key)
        directory = (self.migration.root / (item.get("path") or ".")).resolve()
        path = find_interface(directory)
        metadata = {}
        if path:
            try:
                metadata = self.interface.preview_interface(path)
            except (OSError, ValueError, TypeError, KeyError, ConfigLoadError):
                logger.exception("无法读取资源包 %s", path)
        return BundleInfo(key, item.get("name") or key, directory, metadata)

    def snapshot(self):
        return tuple(self.get(key) for key in self.configs.list_bundles())

    def entries(self):
        return [
            (b.key, b.directory, b.interface) for b in self.snapshot() if b.interface
        ]

    def _guard(self, *directories):
        if not self.enabled:
            raise BundleError(self.tr("Enable multi-resource adaptation first."))
        if (
            self._closing
            or not self.configs.can_manage_configs()
            or self.updates.occupies(*directories)
        ):
            raise ConfigBusy(self.tr("The resource is in use. Please try again later."))

    def plan_removal(self, key):
        try:
            item = self.get(key)
            related = []
            for cid in self.configs.repo.list_configs():
                config = self.configs.get_config(cid)
                if config is None:
                    raise BundleError(self.tr("The configuration list has changed."))
                if config.bundle == key:
                    related.append((cid, config.name))
            return BundleRemoval(key, item.title, item.directory, tuple(related))
        except (OSError, ValueError, ConfigLoadError, TypeError) as exc:
            raise BundleError(
                self.tr("Unable to check the configurations for this bundle.")
            ) from exc

    def remove(self, plan: BundleRemoval):
        self._guard(plan.directory)
        ids = tuple(key for key, _ in plan.related)
        if self.importing or any(self.instances.in_use(cid) for cid in ids):
            raise ConfigBusy(plan.key)
        with bundle_lock(plan.directory, update=True), ExitStack() as locks:
            for key in sorted(ids):
                locks.enter_context(self.configs.repo.execution(key))
            if (
                self.plan_removal(plan.key) != plan
                or not self.configs.index_is_current()
            ):
                raise BundleError(
                    self.tr(
                        "The bundle or its configurations have changed. Please confirm again."
                    )
                )
            if not self.configs.remove_bundle_and_configs(plan.key, ids):
                raise BundleError(
                    self.tr(
                        "Cannot remove this bundle. Keep at least one valid configuration."
                    )
                )
            for key in ids:
                self.retire(key)
        self.changed.emit()

    def source_name(self, file: Path) -> str:
        if (
            file.name.lower() not in {"interface.jsonc", "interface.json"}
            or not file.is_file()
        ):
            raise BundleError(
                self.tr("Please select interface.json or interface.jsonc file")
            )
        if find_interface(file.parent) != file:
            raise BundleError(
                self.tr("Select interface.jsonc when both Interface files are present.")
            )
        return validated_bundle_name(JsonConfigRepository._load_json(file).get("name"))

    def submit_import(self, file, display_name) -> str:
        if self.importing or self._closing:
            raise ConfigBusy(self.tr("A resource import is already in progress."))
        loop = asyncio.get_running_loop()
        self._token = uuid4().hex
        self._cancel = Event()
        self._job = loop.create_task(self._import(Path(file), display_name.strip()))
        return self._token

    def cancel_import(self, token):
        if token and token == self._token:
            self._cancel.set()

    def begin_shutdown(self):
        self._closing = True
        self._cancel.set()

    async def wait_idle(self):
        if self._job and not self._job.done():
            await asyncio.shield(self._job)

    async def _import(self, file, display_name):
        key = error = ""
        try:
            key = await self._install(file.resolve(), display_name)
        except ConfigBusy:
            error = self.tr("The resource is in use. Please try again later.")
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
            logger.exception("导入资源包失败")
            error = str(exc)
        finally:
            token, self._token = self._token, ""
            if not self._closing:
                if key:
                    self.changed.emit()
                self.import_finished.emit(token, key, error)

    def _check_import(self, key, source, target):
        self._guard(source, target)
        if self._cancel.is_set():
            raise BundleError(self.tr("Import cancelled."))
        if not self.configs.index_is_current():
            raise BundleError(self.tr("The configuration list has changed."))
        for existing in self.configs.list_bundles():
            if key.casefold() == existing.casefold():
                raise BundleError(self.tr("Bundle name already exists"))
            path = self.configs.get_bundle(existing).get("path") or "."
            if (self.migration.root / path).resolve() in (source, target):
                raise BundleError(self.tr("This directory is already registered."))
        if source != target and (target.exists() or target.is_symlink()):
            raise BundleError(
                self.tr("Bundle destination already exists: {}").format(target)
            )

    def _copy(self, source, staging):
        def copy_file(src, dest):
            if self._cancel.is_set():
                raise BundleError(self.tr("Import cancelled."))
            return shutil.copy2(src, dest)

        def reject_links(directory, names):
            for name in names:
                path = Path(directory) / name
                if path.is_symlink() or path.resolve() != path.absolute():
                    raise OSError(f"Linked resource: {path}")
            return set()

        shutil.copytree(source, staging, copy_function=copy_file, ignore=reject_links)

    async def _install(self, file, title):
        key = self.source_name(file)
        source = file.parent
        target = self.migration.destination(key)
        if source != target and (
            target.is_relative_to(source) or source.is_relative_to(target)
        ):
            raise BundleError(self.tr("The resource and destination folders overlap."))
        with bundle_lock(source, update=True), ExitStack() as locks:
            if source != target:
                locks.enter_context(bundle_lock(target, update=True))
            self._check_import(key, source, target)
            staging = target
            if source != target:
                target.parent.mkdir(exist_ok=True)
                temporary = locks.enter_context(
                    TemporaryDirectory(prefix=".import-", dir=target.parent)
                )
                staging = Path(temporary) / "files"
                await asyncio.to_thread(self._copy, source, staging)
            self._check_import(key, source, target)
            interface = staging / file.name
            if self.source_name(interface) != key:
                raise BundleError(self.tr("The resource changed during import."))
            InterfaceManager.create_isolated(interface)
            if staging != target:
                staging.rename(target)
            try:
                relative = "./" + target.relative_to(self.migration.root).as_posix()
                if not self.configs.update_bundle(key, relative, title or key):
                    raise BundleError(self.tr("Failed to update bundle path"))
            except Exception:
                if staging != target:
                    target.rename(staging)
                raise
        return key
