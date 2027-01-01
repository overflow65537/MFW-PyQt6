#   This file is part of MFW-ChainFlow Assistant.

#   MFW-ChainFlow Assistant is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as published
#   by the Free Software Foundation, either version 3 of the License,
#   or (at your option) any later version.

#   MFW-ChainFlow Assistant is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty
#   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See
#   the GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with MFW-ChainFlow Assistant. If not, see <https://www.gnu.org/licenses/agpl-3.0.html>.

#   Contact: err.overflow@gmail.com
#   Copyright (C) 2024-2025  MFW-ChainFlow Assistant. All rights reserved.

# This file incorporates work covered by the following copyright and
# permission notice:
#
#     AUTO_MAA Copyright (C) 2024-2025 DLmaster361
#     https://github.com/DLmaster361/AUTO_MAA


"""
MFW-ChainFlow Assistant
MFW-ChainFlow Assistant 公告面板
原作者:DLmaster361
地址:https://github.com/DLmaster361/AUTO_MAA
修改:overflow65537
"""

import re
from collections.abc import Iterable, Mapping
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QHBoxLayout,
    QVBoxLayout,
)
from qfluentwidgets import (
    BodyLabel,
    CardWidget,
    HeaderCardWidget,
    PrimaryPushButton,
    ScrollArea,
)

from app.utils.markdown_helper import remote_image_cache, render_markdown
from app.utils.rich_text_helper import apply_rich_text_html
from app.widget.dialogs import MessageBoxBase

# 以下代码引用自 AUTO_MAA 项目的 ./app/ui/Widget.py 文件，用于创建公告对话框
Sections = Mapping[str, str] | Iterable[tuple[str, str]]


class NoticeMessageBox(MessageBoxBase):
    """公告对话框"""

    def __init__(
        self, parent, title: str, content: Sections, *, base_path: Path | None = None
    ):
        super().__init__(parent)
        self._base_path = base_path
        self._last_rendered_text = ""
        sections = tuple(content.items() if isinstance(content, Mapping) else content)
        self.index = self.NoticeIndexCard(title, sections, self)

        self.text = BodyLabel(self)
        self.text.setWordWrap(True)
        self.text.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.scroll_area = ScrollArea(self)
        self.scroll_area.enableTransparentBackground()
        self.scroll_area.setWidgetResizable(True)  # 允许内容自适应大小
        self.scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )  # 隐藏水平滚动条
        self.scroll_area.setWidget(self.text)

        self.button_yes = PrimaryPushButton(
            self.tr("Confirm and never show again"), self
        )
        self.button_cancel = PrimaryPushButton(self.tr("Confirm"), self)

        self.buttonGroup.hide()

        self.v_layout = QVBoxLayout()
        self.v_layout.addWidget(self.scroll_area)
        self.button_layout = QHBoxLayout()
        self.button_layout.addWidget(self.button_yes)
        self.button_layout.addWidget(self.button_cancel)
        self.v_layout.addLayout(self.button_layout)

        self.h_layout = QHBoxLayout()
        index_scroll = ScrollArea(self)
        index_scroll.enableTransparentBackground()
        index_scroll.setWidgetResizable(True)
        index_scroll.setWidget(self.index)
        self.h_layout.addWidget(index_scroll)
        self.h_layout.addLayout(self.v_layout)
        self.h_layout.setStretch(0, 1)
        self.h_layout.setStretch(1, 3)

        self.viewLayout.addLayout(self.h_layout)
        self._fit_to_window()

        self.index.index_changed.connect(self.__update_text)
        self.button_yes.clicked.connect(self.yesButton.click)
        self.button_cancel.clicked.connect(self.cancelButton.click)
        remote_image_cache.image_cached.connect(self._on_remote_image_cached)
        if sections:
            self.__update_text(sections[0][1])
        else:
            self.text.setText(self.tr("No information available"))

    def _fit_to_window(self):
        self.widget.setFixedSize(
            min(1000, max(1, self.width() - 48)),
            min(640, max(1, self.height() - 48)),
        )

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_to_window()

    def __update_text(self, text: str):
        self._last_rendered_text = text

        html = render_markdown(text, base_path=self._base_path)
        html = re.sub(
            r"<code>(.*?)</code>",
            r"<span style='color: #009faa;'>\1</span>",
            html,
        )
        html = re.sub(
            r'(<a\s+[^>]*href="[^"]+"[^>]*)>', r'\1 style="color: #009faa;">', html
        )
        html = re.sub(r"<li><p>(.*?)</p></li>", r"<p><strong>◆ </strong>\1</p>", html)
        html = re.sub(r"<ul>(.*?)</ul>", r"\1", html)

        apply_rich_text_html(self.text, f"<body>{html}</body>")

    @Slot(str)
    def _on_remote_image_cached(self, url: str):
        if url and url in self._last_rendered_text:
            self.__update_text(self._last_rendered_text)

    class NoticeIndexCard(HeaderCardWidget):
        index_changed = Signal(str)

        # Fluent wraps the base constructor in a singledispatchmethod descriptor.
        def __init__(  # pyright: ignore[reportIncompatibleVariableOverride]
            self, title: str, content, parent=None
        ):
            super().__init__(parent)
            self.setTitle(title)

            self.Layout = QVBoxLayout()
            self.viewLayout.addLayout(self.Layout)
            self.viewLayout.setContentsMargins(3, 0, 3, 3)

            self.index_cards: list[QuantifiedItemCard] = []

            for index, text in content:
                self.index_cards.append(QuantifiedItemCard([index, ""]))
                self.index_cards[-1].clicked.connect(
                    partial(self.index_changed.emit, text)
                )
                self.Layout.addWidget(self.index_cards[-1])

            self.Layout.addStretch(1)


class QuantifiedItemCard(CardWidget):
    def __init__(self, item: list, parent=None):
        super().__init__(parent)

        self.Layout = QHBoxLayout(self)

        self.Name = BodyLabel(item[0], self)
        self.Numb = BodyLabel(str(item[1]), self)

        self.Layout.addWidget(self.Name)
        self.Layout.addStretch(1)
        self.Layout.addWidget(self.Numb)


class DelayedCloseNoticeMessageBox(NoticeMessageBox):
    """带延迟关闭功能的公告对话框

    在打开后5秒内无法关闭，适用于第一次打开或公告更新时自动弹出的场景。
    """

    def __init__(
        self,
        parent,
        title: str,
        content: Sections,
        enable_delay=True,
        *,
        base_path=None,
    ):
        super().__init__(parent, title, content, base_path=base_path)
        self._enable_delay = enable_delay
        self._can_close = not enable_delay
        self._delay_timer = QTimer(self)
        self._delay_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._delay_timer.setSingleShot(True)
        self._delay_timer.timeout.connect(self._enable_close)
        self._countdown_timer = QTimer(self)
        self._countdown_timer.timeout.connect(self._update_countdown)
        self._countdown_label = BodyLabel("", self)
        self.button_layout.addWidget(self._countdown_label)
        self._countdown_label.setVisible(enable_delay)

    def showEvent(self, e):
        super().showEvent(e)
        if self._enable_delay:
            self._can_close = False
            self.button_yes.setEnabled(False)
            self.button_cancel.setEnabled(False)
            self._delay_timer.start(5000)
            self._countdown_timer.start(250)
            self._update_countdown()

    def _update_countdown(self):
        seconds = max(1, (self._delay_timer.remainingTime() + 999) // 1000)
        self._countdown_label.setText(f"({seconds}s)")

    def _enable_close(self):
        self._can_close = True
        self.button_yes.setEnabled(True)
        self.button_cancel.setEnabled(True)
        self._delay_timer.stop()
        self._countdown_timer.stop()
        self._countdown_label.clear()

    def hideEvent(self, event):
        self._delay_timer.stop()
        self._countdown_timer.stop()
        super().hideEvent(event)

    def done(self, code):
        if self._can_close:
            super().done(code)

    def closeEvent(self, event):
        if self._can_close:
            super().closeEvent(event)
        else:
            event.ignore()
