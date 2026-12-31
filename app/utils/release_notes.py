from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from app.utils.logger import logger


def _safe_path_segment(value: str, fallback: str = "MFW_CFA") -> str:
    """Return a single safe path segment (no traversal / separators)."""
    text = str(value or "").strip().replace("\\", "/")
    for ch in ("<", ">", ":", '"', "|", "?", "*"):
        text = text.replace(ch, "_")

    parts = [p for p in text.split("/") if p and p not in (".", "..")]
    if not parts:
        return fallback

    sanitized = "_".join(parts).strip(" .")
    return sanitized or fallback


def _safe_version_file_stem(version: str, fallback: str = "latest") -> str:
    """Return a filesystem-safe release note stem while preserving version readability."""
    text = str(version or "").strip()
    if not text:
        return fallback

    for ch in ("<", ">", ":", '"', "|", "?", "*", "/", "\\"):
        text = text.replace(ch, "-")

    text = text.strip(" .")
    return text or fallback


def _version_part_key(part: str) -> tuple[int, int | str]:
    if part.isdigit():
        return (1, int(part))
    return (0, part.lower())


def _release_note_sort_key(
    version: str,
) -> tuple[tuple[int, ...], tuple[int, tuple[tuple[int, int | str], ...]], str]:
    """Build a descending-friendly sort key for semantic-ish version strings."""
    raw = str(version or "").strip()
    normalized = raw.lstrip("vV")
    match = re.match(r"^(\d+(?:\.\d+)*)?(?:[-_.]?(.+))?$", normalized)
    if not match:
        return ((), (-1, ()), raw.lower())

    core_text = match.group(1) or ""
    suffix_text = (match.group(2) or "").strip()
    core = tuple(int(part) for part in core_text.split(".") if part.isdigit())

    if not suffix_text:
        suffix_rank = 3
        suffix_parts: tuple[tuple[int, int | str], ...] = ()
    else:
        first_token = re.split(r"[._-]", suffix_text, maxsplit=1)[0].lower()
        if first_token.startswith("rc"):
            suffix_rank = 2
        elif first_token.startswith("beta"):
            suffix_rank = 1
        elif first_token.startswith("alpha"):
            suffix_rank = 0
        else:
            suffix_rank = -1
        suffix_parts = tuple(
            _version_part_key(part) for part in re.split(r"[._-]", suffix_text) if part
        )

    return (core, (suffix_rank, suffix_parts), raw.lower())


def resolve_project_name(
    interface_data: Mapping[str, Any] | None,
    *,
    cached_name: str | None = None,
    default_name: str = "MFW_CFA",
) -> str:
    """Resolve project name for release note storage."""
    if cached_name:
        return _safe_path_segment(cached_name, default_name)

    if interface_data:
        name = str(interface_data.get("name", "") or "").strip()
        if name:
            return _safe_path_segment(name, default_name)

    return _safe_path_segment(default_name, "MFW_CFA")


def release_note_path(project_name: str, version: str) -> Path:
    """本地更新日志文件路径：./release_notes/<项目名>/<版本>.md。"""
    safe_project_name = _safe_path_segment(project_name)
    safe_version = _safe_version_file_stem(version)
    return Path("./release_notes") / safe_project_name / f"{safe_version}.md"


def _release_notes(project_name: str) -> Iterator[tuple[str, str]]:
    folder = Path("release_notes") / _safe_path_segment(project_name)
    try:
        paths = sorted(
            folder.glob("*.md"),
            key=lambda path: _release_note_sort_key(path.stem),
            reverse=True,
        )
    except OSError as exc:
        logger.warning("无法列出更新日志: %s", exc)
        return
    for path in paths:
        try:
            yield path.stem, path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            logger.warning("无法读取更新日志 %s: %s", path, exc)


def latest_release_note(project_name: str) -> tuple[str, str] | None:
    """Read only the newest readable entry for the dashboard."""
    latest = next(_release_notes(project_name), None)
    if project_name == "MFW-PyQt6":
        legacy = next(_release_notes("MFW_CFA"), None)
        if legacy and (
            not latest
            or _release_note_sort_key(legacy[0]) > _release_note_sort_key(latest[0])
        ):
            return legacy
    return latest


def load_release_notes(project_name: str) -> dict[str, str]:
    """Load local notes in the same order as the dashboard."""
    notes = dict(_release_notes(project_name))
    if project_name == "MFW-PyQt6":
        for version, note in _release_notes("MFW_CFA"):
            notes.setdefault(version, note)
        return dict(
            sorted(
                notes.items(),
                key=lambda pair: _release_note_sort_key(pair[0]),
                reverse=True,
            )
        )
    return notes


def save_release_note(project_name: str, version: str, content: str) -> Path | None:
    """Save a release note file and return its path when successful."""
    file_path = release_note_path(project_name, version)
    try:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding="utf-8")
    except (OSError, ValueError) as exc:
        logger.error("保存更新日志失败: %s", exc)
        return None

    return file_path


def ensure_release_note(project_name: str, version: str, content: str) -> Path | None:
    """Locally missing release note is filled in; an existing one is kept as is.

    更新日志只在「检查更新发现新版本」时才会落盘，所以全新下载的用户本地
    release_notes/ 是空的：他们的界面版本与最新 tag 相同，检查结果是
    no_need，body 会被直接丢掉。启动时的检查本来就带回了最新 release 的
    body，这里把它补写进本地日志，不额外发起任何请求。
    """
    text = str(content or "")
    if not text.strip():
        return None

    file_path = release_note_path(project_name, version)
    if project_name == "MFW-PyQt6" and not file_path.exists():
        legacy = release_note_path("MFW_CFA", version)
        if legacy.is_file():
            return legacy
    if file_path.exists():
        logger.debug("更新日志已存在，跳过补写: %s", file_path)
        return file_path

    try:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(text, encoding="utf-8")
    except (OSError, ValueError) as exc:
        logger.error("补写更新日志失败: %s", exc)
        return None

    logger.info("已按检查结果补写更新日志: %s", file_path)
    return file_path
