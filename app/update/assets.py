"""Filter out packages the destination cannot install before ranking candidates."""

import re
from urllib.parse import urlsplit

from .models import UpdateKind, UpdateRequest

_PLATFORM = {
    "win": {"win", "windows", "win64"},
    "macos": {"mac", "macos", "osx", "darwin"},
    "linux": {"linux"},
    "other": {"android", "ios", "win32"},
}
_ARCH = {
    "x86_64": {"x86_64", "amd64", "x64", "win64"},
    "aarch64": {"aarch64", "arm64"},
    "other": {"i386", "i686", "x86", "armv7", "arm32", "riscv64"},
}


def download_url(value) -> str:
    if not isinstance(value, str):
        return ""
    try:
        url = urlsplit(value.strip())
        if (
            url.scheme == "https"
            and url.hostname
            and not url.username
            and not url.password
        ):
            return value.strip()
    except ValueError:
        pass
    return ""


def _formats(request: UpdateRequest) -> tuple[str, ...]:
    windows = request.query.os == "win"
    if request.target.kind == UpdateKind.APPLICATION:
        return (".zip",) if windows else (".tar.gz", ".tgz", ".zip")
    if request.target.kind == UpdateKind.BUNDLE:
        return (".zip", ".tar.gz", ".tgz") if windows else (".tar.gz", ".tgz", ".zip")
    if windows:
        return (".zip", ".7z", ".tar.gz", ".tgz", ".exe")
    return (".tar.gz", ".tgz", ".7z", ".zip")


def _rank(name: str, request: UpdateRequest, version: str) -> tuple | None:
    formats = _formats(request)
    suffix = next(
        (extension for extension in formats if name.endswith(extension)), None
    )
    if not suffix:
        return None
    parts = set(re.findall(r"x86[_-]64|[a-z0-9]+", name.replace("x86-64", "x86_64")))
    if parts & {"incremental", "patch", "symbols", "debug", "pdb", "hotfix"}:
        return None
    platforms = {key for key, aliases in _PLATFORM.items() if parts & aliases}
    arches = {key for key, aliases in _ARCH.items() if parts & aliases}
    query = request.query
    if (platforms and query.os not in platforms) or (
        arches and query.arch not in arches
    ):
        return None
    if request.target.kind == UpdateKind.APPLICATION and (
        platforms != {query.os}
        or arches != {query.arch}
        or not name.startswith("mfw-pyqt6-")
    ):
        return None
    project = request.target.project.strip().lower()
    return (
        int(bool(platforms)) + int(bool(arches)),
        -formats.index(suffix),
        bool(project and project in name),
        version.lower().lstrip("v") in name,
        "mfw_cfa" in name,
    )


def select_asset(assets, request: UpdateRequest, version: str) -> dict | None:
    if not isinstance(assets, list):
        return None
    best = score = None
    for asset in assets:
        if not isinstance(asset, dict) or not download_url(
            asset.get("browser_download_url")
        ):
            continue
        name = asset.get("name")
        if not isinstance(name, str):
            continue
        rank = _rank(name.lower(), request, version)
        if rank is not None and (score is None or rank > score):
            best, score = asset, rank
    return best
