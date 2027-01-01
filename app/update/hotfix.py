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


def prepare(archive: VerifiedArchive, root: Path, checkpoint: Callable) -> None:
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

    interfaces = [root / name for name in INTERFACE_NAMES if (root / name).is_file()]
    if not interfaces:
        raise ValueError("Missing hotfix interface")
    for path in interfaces:
        interface = jsonc.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(interface, dict) or not interface:
            raise ValueError("Invalid hotfix interface")


def _targets(request: UpdateRequest, staged: Path, interfaces: list[Path]):
    bundle = request.target.directory
    replacements = set()
    for raw in request.resource_paths:
        value = raw.replace("{PROJECT_DIR}", "").strip().lstrip("\\/")
        if not value:
            continue
        resource = bundle / value
        if resource.is_dir():
            replacements.add(resource / "pipeline")
    if (staged / "agent").is_dir():
        replacements.add(bundle / "agent")
    files = set(interfaces)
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
        ):
            raise ValueError("Invalid hotfix target")
    directories = sorted(
        path for path in replacements if not replacements.intersection(path.parents)
    )
    files = sorted(
        path for path in files if not replacements.intersection(path.parents)
    )
    return directories, files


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
) -> None:
    """A late cancellation cannot relabel a committed update as cancelled."""
    bundle = request.target.directory
    staged = staging.directory / "staged"
    backup = staging.directory / "backup"
    interfaces = [bundle / "interface.jsonc", bundle / "interface.json"]
    with bundle_lock(bundle, update=True):
        checkpoint()
        directories, files = _targets(request, staged, interfaces)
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
            for interface in interfaces:
                if not (staged / interface.name).is_file():
                    interface.unlink(missing_ok=True)
            shutil.copytree(staged, bundle, dirs_exist_ok=True)
            if not sync_interface_after_hotfix(interfaces, version, bundle):
                raise RuntimeError("failed to sync hotfix interface")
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
