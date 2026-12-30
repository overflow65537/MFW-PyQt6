"""首次运行资源包前的身份确认（防止误跑恶意资源）。"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping
from urllib.parse import urlparse

from pathlib import Path
from app.core.config.locks import write_lock
from app.core.config.repository import JsonConfigRepository
from app.core.config.settings import read_settings

MAX_ACKNOWLEDGED_RESOURCE_RUNS = 200


def parse_github_owner_repo(url: str) -> tuple[str, str] | None:
    """从 GitHub 仓库地址解析 owner/repo。"""
    text = str(url or "").strip()
    if not text:
        return None
    if text.startswith("git@"):
        _, _, rest = text.partition(":")
        parts = [part for part in rest.strip().strip("/").split("/") if part]
        if len(parts) < 2:
            return None
        return parts[0], _strip_git_suffix(parts[1])

    parsed = urlparse(text if "://" in text else f"https://{text}")
    host = (parsed.hostname or "").lower()
    if host not in {"github.com", "www.github.com"}:
        return None
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2:
        return None
    return parts[0], _strip_git_suffix(parts[1])


def _strip_git_suffix(name: str) -> str:
    text = str(name or "").strip()
    if text.lower().endswith(".git"):
        return text[:-4]
    return text


def build_resource_run_identity(interface: Mapping[str, Any] | None) -> dict[str, str]:
    """从 interface 提取需要向用户展示、并用于记住确认的身份信息。"""
    data = interface if isinstance(interface, Mapping) else {}
    name = str(data.get("label") or "").strip()
    if name.startswith("$"):
        name = ""
    if not name:
        name = str(data.get("title") or "").strip()
    if name.startswith("$"):
        name = ""
    if not name:
        name = str(data.get("name") or "").strip()
    github = str(data.get("github") or data.get("url") or "").strip()
    contact = str(data.get("contact") or "").strip()
    owner = ""
    repo = ""
    parsed = parse_github_owner_repo(github)
    if parsed is not None:
        owner, repo = parsed
    return {
        "name": name,
        "github": github,
        "github_owner": owner,
        "github_repo": repo,
        "contact": contact,
    }


def resource_run_fingerprint(identity: Mapping[str, str] | None) -> str:
    """根据名称 / GitHub / 联系方式生成稳定指纹。任一字段变化都会重新确认。"""
    data = identity if isinstance(identity, Mapping) else {}
    payload = json.dumps(
        {
            "name": str(data.get("name") or "").strip(),
            "github": str(data.get("github") or "").strip(),
            "contact": str(data.get("contact") or "").strip(),
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _fingerprints(settings: dict) -> list[str]:
    value = settings.get("Security", {}).get("acknowledged_resource_runs", "[]")
    try:
        parsed = json.loads(value)
    except (ValueError, TypeError):
        return []
    return (
        [f for f in parsed if isinstance(f, str) and f]
        if isinstance(parsed, list)
        else []
    )


def is_resource_run_acknowledged(identity: Mapping[str, str], workdir: Path) -> bool:
    settings = read_settings(workdir / "config/config.json")
    return resource_run_fingerprint(identity) in _fingerprints(settings)


def acknowledge_resource_run(identity: Mapping[str, str], workdir: Path) -> None:
    path = workdir / "config/config.json"
    fingerprint = resource_run_fingerprint(identity)
    with write_lock(path):
        data = read_settings(path)
        fingerprints = [f for f in _fingerprints(data) if f != fingerprint]
        fingerprints.append(fingerprint)
        data.setdefault("Security", {})["acknowledged_resource_runs"] = json.dumps(
            fingerprints[-MAX_ACKNOWLEDGED_RESOURCE_RUNS:]
        )
        JsonConfigRepository._save_json(path, data)
