"""Read the ordered resource announcements and compare persisted v3 signatures."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from app.utils.logger import logger


@dataclass(frozen=True, slots=True)
class Announcement:
    sections: tuple[tuple[str, str], ...]
    welcome: str

    @property
    def signature(self):
        text = json.dumps(self.sections, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    @property
    def welcome_md5(self):
        if not self.welcome:
            return ""
        return hashlib.md5(
            self.welcome.encode("utf-8"), usedforsecurity=False
        ).hexdigest()

    def record(self):
        return json.dumps(
            {"v": 3, "sig": self.signature, "welcome_md5": self.welcome_md5}
        )

    def changed(self, record):
        if not self.sections:
            return False
        try:
            stored = json.loads(record or "{}")
        except (json.JSONDecodeError, TypeError):
            return True
        if not isinstance(stored, dict):
            return True
        if signature := stored.get("sig") or stored.get("signature"):
            return signature != self.signature
        # Legacy records covered only the welcome text.
        old = stored.get("welcome_md5") or stored.get("welcomeMd5")
        return not self.welcome or len(self.sections) > 1 or self.welcome_md5 != old


def read_announcement(root: Path, welcome_title: str, welcome: str):
    sections = [(welcome_title, welcome)] if welcome else []
    directory = root / "resource" / "announcement"
    for path in sorted(directory.glob("*.md")):
        try:
            content = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            logger.warning("加载公告文件失败 %s", path)
            continue
        if not content:
            continue
        headings = (
            line.strip().lstrip("#").strip()
            for line in content.splitlines()
            if line.strip().startswith("#")
        )
        sections.append((next(filter(None, headings), path.stem), content))
    return Announcement(tuple(sections), welcome)
