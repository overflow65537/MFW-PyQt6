"""Resource layers shared by desktop update requests and the bundle installer."""

from collections.abc import Iterator
from pathlib import Path


def path_items(value: object) -> list:
    if isinstance(value, str):
        return [value]
    return value if isinstance(value, list) else []


def resource_paths(interface: dict) -> Iterator[str]:
    for group, field in (("resource", "path"), ("controller", "attach_resource_path")):
        entries = interface.get(group)
        if not isinstance(entries, list):
            continue
        for item in entries:
            if isinstance(item, dict):
                for path in path_items(item.get(field)):
                    if isinstance(path, str) and path.strip():
                        yield path.strip()


def resolve_resource_path(bundle_base: Path, raw_path: object) -> Path | None:
    """Only bundle-local paths may nominate files for an in-place update."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    value = raw_path.strip()
    if value.startswith("{PROJECT_DIR}"):
        value = value.removeprefix("{PROJECT_DIR}").strip().lstrip("\\/")
    relative = Path(value)
    base = bundle_base.resolve()
    if relative.anchor or ".." in relative.parts or ":" in value:
        raise ValueError("Invalid resource path")
    path = base / relative
    if path.resolve() != path:
        raise ValueError("Linked resource path")
    return path
