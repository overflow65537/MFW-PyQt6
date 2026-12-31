"""Display-only log formatting. Stored records and debug output stay plain."""

import re
from html import escape

from app.utils.markdown_helper import render_markdown

ERROR_HINT = re.compile(
    r"\s*(?:错误|錯誤|失败|失敗|error|failed|failure)\W*", re.IGNORECASE
)
COLOR_TAG = re.compile(r"\[color:([^\]]+)\](.*?)\[/color\]", re.IGNORECASE | re.DOTALL)
COLOR_VALUE = re.compile(r"[#a-zA-Z0-9(),.%/\s-]{1,64}")
HTML_TAG = re.compile(r"<[a-zA-Z][^>]*>")
MARKDOWN_HINT = re.compile(
    r"#{1,6}\s|\*\*[^*]+\*\*|(?<!\*)\*(?!\*)[^*]+\*(?!\*)"
    r"|```|`[^`]+`|\[[^\]]+\]\([^)]+\)"
    r"|^\s*(?:[-*+>]|\d+\.)\s+"
    r"|\|[^|]+\|[^|]+.*\n.*\|[\s\-=:]+\|",
    re.MULTILINE,
)


def display_level(level: str, text: str) -> str:
    level = (level or "INFO").upper()
    if level in {"ERROR", "CRITICAL"}:
        return level
    if ERROR_HINT.fullmatch(text):
        return "ERROR"
    return "WARNING" if level == "WARNING" else "INFO"


def format_message(text: str, base_color: str) -> tuple[str, bool]:
    """Return the label content and whether it should use Qt rich text."""
    if COLOR_TAG.search(text):
        parts = []
        start = 0
        for match in COLOR_TAG.finditer(text):
            if match.start() > start:
                parts.append(render_markdown(text[start : match.start()]))
            color = match[1].strip()
            if not COLOR_VALUE.fullmatch(color):
                color = base_color
            parts.append(
                f'<span style="color: {color};">{render_markdown(match[2])}</span>'
            )
            start = match.end()
        if start < len(text):
            parts.append(render_markdown(text[start:]))
        return "".join(parts), True

    if HTML_TAG.search(text) or MARKDOWN_HINT.search(text):
        rendered = render_markdown(text)
        if HTML_TAG.search(rendered):
            return rendered, True
    if "\n" in text:
        return escape(text).replace("\n", "<br>"), True
    # Qt.PlainText displays HTML entities literally.
    return text, False
