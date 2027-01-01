from __future__ import annotations

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QVBoxLayout
from qfluentwidgets import BodyLabel

from app.utils.markdown_helper import render_markdown
from app.utils.rich_text_helper import apply_rich_text_html
from app.widget.visual import CAPTION, SECONDARY, TEXT, PanelCard, set_text_color


class LatestRelease(PanelCard):
    def __init__(self, note, parent=None):
        super().__init__(parent)
        self.setObjectName("V5SystemCard")
        self.setBorderRadius(8)
        self.setClickEnabled(False)

        box = QVBoxLayout(self)
        box.setContentsMargins(22, 18, 22, 18)
        box.setSpacing(10)

        header = BodyLabel(
            QCoreApplication.translate("DashboardInterface", "Update Log"), self
        )
        header.setObjectName("V5SectionTitle")
        set_text_color(header, TEXT)
        box.addWidget(header)

        self.version = BodyLabel(self)
        self.version.setObjectName("V5InfoValue")
        self.version.setWordWrap(True)
        box.addWidget(self.version)
        self.content = BodyLabel(self)
        self.content.setObjectName("V5InfoKey")
        self.content.setWordWrap(True)
        box.addWidget(self.content)
        self.hint = BodyLabel(
            QCoreApplication.translate(
                "DashboardInterface",
                "View full changelog in Settings > Open update log.",
            ),
            self,
        )
        self.hint.setObjectName("V5InfoKey")
        self.hint.setWordWrap(True)
        set_text_color(self.hint, CAPTION)
        box.addWidget(self.hint)
        self.render_note(note)

    def render_note(self, note):
        set_text_color(self.version, TEXT if note else SECONDARY)
        self.content.setVisible(note is not None)
        self.hint.setVisible(note is not None)
        if note is None:
            self.content.clear()
            self.version.setText(
                QCoreApplication.translate(
                    "DashboardInterface",
                    "No update log found locally.\n\n"
                    "Please check for updates first, or visit the GitHub releases page.",
                )
            )
            return
        version, content = note
        self.version.setText(version)
        apply_rich_text_html(self.content, render_markdown(content))
