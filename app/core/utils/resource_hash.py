"""热更新按运行时顺序验证资源层。仅主资源的 hash 是可选的。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .active_options import is_applicable
from .resource_paths import path_items, resolve_resource_path

logger = logging.getLogger(__name__)


class ResourceLoadError(RuntimeError):
    """The candidate bundle could not be loaded by MaaFramework."""


def _paths(base: Path, items: list, *, optional: bool = False) -> tuple[Path, ...]:
    paths = []
    for item in items:
        path = resolve_resource_path(base, item)
        if path is None or not path.is_dir():
            if optional:
                continue
            raise ResourceLoadError(f"Missing resource directory: {item}")
        paths.append(path)
    if not paths and not optional:
        raise ResourceLoadError("Empty resource path")
    return tuple(paths)


def _load(paths: tuple[Path, ...], resource: Any = None) -> Any:
    path = paths[0]
    try:
        if resource is None:
            from maa.resource import Resource

            resource = Resource()
            resource.use_cpu()
        for path in paths:
            if not resource.post_bundle(path).wait().succeeded:
                raise ResourceLoadError(f"Resource load failed: {path}")
    except ResourceLoadError:
        raise
    except Exception as exc:
        raise ResourceLoadError(f"Unable to load resource: {path}") from exc
    return resource


def _read_resource_hash(resource: Any) -> str | None:
    try:
        actual_hash = getattr(resource, "hash", "")
        if callable(actual_hash):
            actual_hash = actual_hash()
        return str(actual_hash or "").strip() or None
    except Exception as exc:  # noqa: BLE001 - only the optional native getter can fail here
        logger.warning("[热更新] 读取 MaaResourceGetHash 失败: %s", exc)
        return None


def compute_resource_hash_for_paths(
    bundle_base: Path | str,
    path_items: list[object],
) -> str | None:
    """独立查询 hash 时保持尽力而为的行为。"""
    try:
        return _read_resource_hash(_load(_paths(Path(bundle_base), path_items)))
    except ResourceLoadError as exc:
        logger.warning("[热更新] 无法计算资源 hash: %s", exc)
        return None


def _validate_resource(base: Path, entry: dict, controllers: list) -> str | None:
    primary = _paths(base, path_items(entry.get("path")))
    resource = _load(primary)
    # TaskFlowRunner checks the hash before loading controller-specific layers.
    value = _read_resource_hash(resource)
    checked = set()
    for controller in controllers:
        if not isinstance(controller, dict):
            raise ResourceLoadError("Invalid controller entry")
        if not is_applicable(
            entry, str(controller.get("name", "")), str(entry.get("name", ""))
        ):
            continue
        extra = _paths(
            base, path_items(controller.get("attach_resource_path")), optional=True
        )
        if not extra or extra in checked:
            continue
        # Alternative controllers must never inherit one another's overrides.
        if checked:
            resource = _load(primary)
        _load(extra, resource)
        checked.add(extra)
    return value


def apply_resource_hashes_to_interface(
    interface: dict[str, Any],
    bundle_path: Path | str,
    *,
    require_load: bool = False,
) -> int:
    """回填主资源 hash。安装时必须验证所有资源及其适用的控制器附加层。"""
    resources = interface.get("resource", [])
    if not isinstance(resources, list):
        if require_load:
            raise ResourceLoadError("Invalid resource list")
        return 0

    controllers = interface.get("controller") or []
    if not isinstance(controllers, list):
        raise ResourceLoadError("Invalid controller list")
    updated = 0
    for entry in resources:
        if not isinstance(entry, dict):
            if require_load:
                raise ResourceLoadError("Invalid resource entry")
            continue
        resource_name = str(entry.get("name", "") or "").strip() or "<unnamed>"
        try:
            hash_value = _validate_resource(Path(bundle_path), entry, controllers)
        except ResourceLoadError as exc:
            logger.error("[热更新] 资源加载失败: name=%s, %s", resource_name, exc)
            if require_load:
                raise
            continue
        if hash_value is None:
            logger.warning("[热更新] 未能计算 resource.hash: name=%s", resource_name)
            continue
        old_hash = str(entry.get("hash", "") or "").strip()
        entry["hash"] = hash_value
        updated += 1
        if old_hash != hash_value:
            logger.info(
                "[热更新] resource.hash 已更新: name=%s, %s -> %s",
                resource_name,
                old_hash or "<empty>",
                hash_value,
            )
    return updated
