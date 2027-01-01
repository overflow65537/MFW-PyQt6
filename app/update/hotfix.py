"""Stage an interface subtree, then update one locked bundle with rollback."""

import logging
import shutil
import stat
import tarfile
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

import jsonc

from app.core.config.locks import bundle_lock
from app.core.utils.resource_paths import resolve_resource_path, resource_paths
from app.utils.local_update import Staging
from hotfix_extract import (
    INTERFACE_NAMES,
    agent_dir_parts,
    determine_interface_dir,
    sync_interface_after_hotfix,
)

from .archives import VerifiedArchive, relative_name
from .models import UpdateRequest

logger = logging.getLogger(__name__)

_DEFAULTS = ("default_pipeline.json", "default_pipeline.jsonc")


def _destinations(names: list[str], root: Path) -> dict[str, Path]:
    # Prefer the shallowest interface. Repositories may contain example projects.
    ordered = sorted(names, key=lambda name: len(PurePosixPath(name).parts))
    base = determine_interface_dir(ordered)
    if base is None:
        raise ValueError("Missing hotfix interface")
    agent = agent_dir_parts(base)
    result = {}
    seen = set()
    for name in names:
        parts = relative_name(name).parts
        if parts[: len(base)] == base:
            tail = parts[len(base) :]
        elif parts[: len(agent)] == agent:
            tail = ("agent", *parts[len(agent) :])
        else:
            continue
        destination = root.joinpath(*tail)
        if not tail or destination in seen:
            raise ValueError("Overlapping hotfix entries")
        seen.add(destination)
        result[name] = destination
    if any(parent in seen for dest in seen for parent in dest.parents):
        raise ValueError("File used as a directory")
    return result


def _copy_entry(source, target: Path, checkpoint: Callable) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as output:
        while chunk := source.read(1024 * 1024):
            checkpoint()
            output.write(chunk)


def _check_defaults(layer: Path) -> None:
    defaults = [layer / name for name in _DEFAULTS]
    if any(path.is_dir() for path in defaults) or all(
        path.is_file() for path in defaults
    ):
        raise ValueError("Conflicting hotfix default pipeline")


def prepare(
    archive: VerifiedArchive, root: Path, checkpoint: Callable
) -> tuple[str, ...]:
    """All remote-content failures must surface before acquiring the write lock."""
    if archive.extension == ".zip":
        with zipfile.ZipFile(archive.path) as source:
            members = [item for item in source.infolist() if not item.is_dir()]
            destinations = _destinations([item.filename for item in members], root)
            for item in members:
                if item.filename not in destinations:
                    continue
                if stat.S_ISLNK(item.external_attr >> 16):
                    raise ValueError("Unsupported hotfix link")
                with source.open(item) as stream:
                    _copy_entry(stream, destinations[item.filename], checkpoint)
    elif archive.extension == ".tar.gz":
        with tarfile.open(archive.path, "r:gz") as source:
            members = [item for item in source.getmembers() if not item.isdir()]
            destinations = _destinations([item.name for item in members], root)
            for item in members:
                if item.name not in destinations:
                    continue
                if not item.isfile():
                    raise ValueError("Unsupported hotfix entry")
                stream = source.extractfile(item)
                if stream is None:
                    raise ValueError("Missing hotfix entry data")
                with stream:
                    _copy_entry(stream, destinations[item.name], checkpoint)
                # Keep Unix executable bits without restoring special permissions.
                if item.mode & 0o111:
                    destinations[item.name].chmod(0o755)
    else:
        raise ValueError("Unsupported hotfix format")

    active = None
    for name in INTERFACE_NAMES:  # Match the runtime's jsonc-first priority.
        path = root / name
        if not path.is_file():
            continue
        interface = jsonc.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(interface, dict) or not interface:
            raise ValueError("Invalid hotfix interface")
        if active is None:
            active = interface
    if active is None:
        raise ValueError("Missing hotfix interface")

    supplied = []
    for raw in dict.fromkeys(resource_paths(active)):
        layer = resolve_resource_path(root, raw)
        # A new declaration alone must not clear an unrelated local folder.
        if layer is not None and layer.is_dir():
            _check_defaults(layer)
            supplied.append(raw)
    return tuple(supplied)


def _targets(
    request: UpdateRequest,
    staged: Path,
    interfaces: list[Path],
    incoming_paths: tuple[str, ...],
):
    bundle = request.target.directory
    replacements = set()
    defaults = set()
    for raw in set(request.resource_paths).union(incoming_paths):
        resource = resolve_resource_path(bundle, raw)
        if resource is None:
            continue
        if resource.exists() and not resource.is_dir():
            raise ValueError("Invalid hotfix resource directory")
        if raw not in incoming_paths:
            _check_defaults(staged / resource.relative_to(bundle))
        replacements.add(resource / "pipeline")
        # Both spellings belong to the layer even if the new package has neither.
        defaults.update(resource / name for name in _DEFAULTS)
    if (staged / "agent").is_dir():
        replacements.add(bundle / "agent")
    files = defaults.union(interfaces)
    files.update(
        bundle / path.relative_to(staged)
        for path in staged.rglob("*")
        if path.is_file()
    )
    # Back up each replacement subtree once. Never follow a link into another
    # bundle or into the working directory of this operation.
    reserved = (Path.cwd() / "update").resolve()
    for path in files | replacements:
        resolved = path.resolve()
        if (
            not resolved.is_relative_to(bundle)
            or resolved == bundle
            or reserved.is_relative_to(resolved)
            or resolved.is_relative_to(reserved)
            or resolved != path
            or path.is_symlink()
            or path.is_junction()
            or (path in files and path.is_dir())
            or (path in replacements and path.is_file())
        ):
            raise ValueError("Invalid hotfix target")
    directories = sorted(
        path for path in replacements if not replacements.intersection(path.parents)
    )
    files = sorted(
        path for path in files if not replacements.intersection(path.parents)
    )
    return directories, files, defaults.intersection(files)


def _restore(targets: list[Path], originals: dict[Path, Path]) -> bool:
    restored = True
    for path in targets:
        try:
            saved = originals.get(path)
            if path.is_dir():
                shutil.rmtree(path)
            elif not saved or not saved.is_file():
                path.unlink(missing_ok=True)
            if saved and saved.is_file():
                shutil.copy2(saved, path)
            elif saved:
                shutil.copytree(saved, path, symlinks=True)
        except OSError:
            restored = False
            logger.exception("无法恢复热更新文件 %s", path)
    return restored


def install(
    request: UpdateRequest,
    staging: Staging,
    version: str,
    checkpoint: Callable[[], None],
    *,
    incoming_paths: tuple[str, ...] = (),
) -> None:
    """A late cancellation cannot relabel a committed update as cancelled."""
    bundle = request.target.directory
    staged = staging.directory / "staged"
    backup = staging.directory / "backup"
    interfaces = [bundle / name for name in INTERFACE_NAMES]
    with bundle_lock(bundle, update=True):
        checkpoint()
        directories, files, defaults = _targets(
            request, staged, interfaces, incoming_paths
        )
        targets = [*directories, *files]
        originals = {}
        missing_parents = set()
        for path in targets:
            checkpoint()
            if not path.exists():
                missing_parents.update(
                    p
                    for p in path.parents
                    if p.is_relative_to(bundle) and not p.exists()
                )
                continue
            saved = backup / path.relative_to(bundle)
            saved.parent.mkdir(parents=True, exist_ok=True)
            if path.is_dir():
                shutil.copytree(path, saved, symlinks=True)
            else:
                shutil.copy2(path, saved)
            originals[path] = saved
        checkpoint()
        try:
            for directory in directories:
                if directory.is_dir():
                    shutil.rmtree(directory)
            for path in defaults:
                path.unlink(missing_ok=True)
            # Validate the installed resource stack while the old version is still
            # published. A source archive can already contain the release version.
            shutil.copytree(
                staged,
                bundle,
                dirs_exist_ok=True,
                ignore=lambda directory, _: (
                    INTERFACE_NAMES if Path(directory) == staged else ()
                ),
            )
            incoming = [staged / path.name for path in interfaces]
            if not sync_interface_after_hotfix(incoming, version, bundle):
                raise RuntimeError("failed to sync hotfix interface")
            for source, target in zip(incoming, interfaces):
                if source.is_file():
                    shutil.copy2(source, target)
                else:
                    target.unlink(missing_ok=True)
        except Exception:
            if not _restore(targets, originals):
                staging.recovery = backup
                logger.error("热更新回滚未完成，保留原始文件 %s", backup)
            for path in sorted(
                missing_parents, key=lambda p: len(p.parts), reverse=True
            ):
                if path.is_dir() and not any(path.iterdir()):
                    path.rmdir()
            raise
