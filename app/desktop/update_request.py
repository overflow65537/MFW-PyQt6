"""Capture desktop settings once, before a queued operation can change context."""

import platform
import sys
from pathlib import Path

from cryptography.fernet import InvalidToken

from app.common.config import cfg
from app.update.models import (
    UpdateKind,
    UpdateQuery,
    UpdateRequest,
    UpdateSource,
    UpdateTarget,
)
from app.update.policy import allow_mirror, repository_name
from app.utils.crypto import crypto_manager
from app.utils.install_paths import is_packed, resolve_install_anchor


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _resource_paths(interface):
    for group, field in (("resource", "path"), ("controller", "attach_resource_path")):
        for item in interface.get(group) or ():
            if isinstance(item, dict):
                paths = item.get(field)
                if isinstance(paths, str):
                    paths = [paths]
                if isinstance(paths, list):
                    yield from (path.strip() for path in paths if _text(path))


def query_for(kind: UpdateKind, interface: dict, revision: int = 0) -> UpdateQuery:
    force = bool(cfg.get(cfg.force_github))
    if kind == UpdateKind.APPLICATION:
        rid, repo, channel = "MFW-PyQt6", "overflow65537/MFW-PyQt6", "stable"
    else:
        rid = _text(interface.get("mirrorchyan_rid"))
        repo = repository_name(
            _text(interface.get("github")) or _text(interface.get("url"))
        )
        try:
            channel = cfg.UpdateChannel(
                int(cfg.get(cfg.resource_update_channel))
            ).name.lower()
        except (TypeError, ValueError):
            channel = "stable"
    machine = platform.machine().lower()
    return UpdateQuery(
        rid=rid,
        repository=repo,
        force_github=force,
        channel=channel,
        os={"win32": "win", "darwin": "macos"}.get(sys.platform, sys.platform),
        arch={"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine),
        multiplatform=kind == UpdateKind.APPLICATION
        or bool(interface.get("mirrorchyan_multiplatform")),
        revision=revision if rid and not force else 0,
    )


def _proxy() -> str:
    mode = cfg.get(cfg.proxy)
    if mode not in (0, 1):
        return ""
    scheme, item = (
        ("http", cfg.http_proxy) if mode == 0 else ("socks5", cfg.socks5_proxy)
    )
    address = _text(cfg.get(item))
    if not address:
        return ""
    return address if "://" in address else f"{scheme}://{address}"


def _renamed_executable(os_name: str) -> bool:
    # MFW-Updater v1.0.2 restarts the old entry if a delta writes MFW.exe
    # beside a custom filename. A full package lets it restore the custom name.
    if not is_packed():
        return False
    name = resolve_install_anchor().name
    return name.casefold() != "mfw.exe" if os_name == "win" else name != "MFW"


def prepare_request(
    target: UpdateTarget,
    interface: dict,
    *,
    local: Path | None = None,
    revision: int = 0,
) -> UpdateRequest:
    if target.source == UpdateSource.DROP:
        return UpdateRequest(
            target, local_package=Path(local).resolve() if local else None
        )

    query = query_for(target.kind, interface, revision)
    cdk = token = ""
    unreadable = False
    if allow_mirror(query):
        try:
            encrypted = cfg.get(cfg.Mcdk)
            if encrypted:
                cdk = crypto_manager.decrypt_payload(encrypted).decode("utf-8").strip()
        except (InvalidToken, ValueError, TypeError, OSError, RuntimeError):
            # Invalid ciphertext is not a server rejection. Never log the payload.
            unreadable = True
    if query.repository:
        try:
            encrypted = cfg.get(cfg.github_api_key)
            if encrypted:
                token = crypto_manager.decrypt_text(
                    encrypted, fallback_to_plaintext=True
                ).strip()
        except (InvalidToken, ValueError, TypeError, OSError, RuntimeError):
            token = ""
    return UpdateRequest(
        target,
        query,
        resource_paths=tuple(dict.fromkeys(_resource_paths(interface))),
        cdk=cdk,
        cdk_unreadable=unreadable,
        token=token,
        proxy=_proxy() if query.repository else "",
        verify_ssl=not Path("NO_SSL").exists(),
        renamed_executable=bool(cdk)
        and target.source in (UpdateSource.MANUAL, UpdateSource.STARTUP)
        and target.kind != UpdateKind.BUNDLE
        and _renamed_executable(query.os),
    )
