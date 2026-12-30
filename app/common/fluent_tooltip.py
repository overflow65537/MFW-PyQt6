from __future__ import annotations

from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtGui import Qt as QtGui
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget
from qfluentwidgets import ToolTip, ToolTipFilter, ToolTipPosition
from qfluentwidgets.common.auto_wrap import TextWrap
from qfluentwidgets.common.style_sheet import setCustomStyleSheet

from app.widget.motion import preferences

# 过长 tooltip 在此宽度内自动换行，避免单行横跨整屏
_MAX_TOOLTIP_WIDTH_PX = 300
# TextWrap 字符宽度上限（中文等按 2 计），与上面像素宽度大致对应
_MAX_TOOLTIP_WRAP_CHARS = 32


def _to_plain_text(text: str) -> str:
    """把 interface 描述里的 HTML 转成纯文本，避免按标签字符测量排版。"""
    if not text or not QtGui.mightBeRichText(text):
        return text
    document = QTextDocument()
    document.setHtml(text)
    return document.toPlainText()


def _prepare_tooltip_text(text: str) -> str:
    """将过长文本拆成多行（含无空格长串）。"""
    plain = _to_plain_text(text)
    if not plain:
        return ""
    wrapped, _ = TextWrap.wrap(plain, _MAX_TOOLTIP_WRAP_CHARS, once=False)
    return wrapped


def _fit_tooltip_label(label: QLabel, text: str) -> None:
    """按换行后的内容设置标签尺寸，避免只显示前两行或被横向裁切。"""
    prepared = _prepare_tooltip_text(text)
    # 纯文本渲染：QLabel 不再把内容当富文本重新排版，字体度量与显示一致
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    label.setText(prepared)

    fm = label.fontMetrics()
    lines = prepared.split("\n") if prepared else [""]
    content_width = max((fm.horizontalAdvance(line) for line in lines), default=0)
    use_width = min(_MAX_TOOLTIP_WIDTH_PX, max(content_width, 1))

    label.setFixedWidth(use_width)
    # QLabel 进入固定尺寸后 heightForWidth/sizeHint 不会随 setText 失效，
    # 这里直接按纯文本重新测量，保证文本变短时 tooltip 也能缩回去
    bounds = fm.boundingRect(
        0,
        0,
        use_width,
        10_000,
        int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap),
        prepared,
    )
    label.setFixedHeight(max(bounds.height(), fm.height()))


class _BorderlessToolTip(ToolTip):
    """Use Fluent tooltip colors without visible border/shadow padding."""

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(text, parent)
        # Keep an editor's input-method composition active while hints appear.
        self.setWindowFlags(
            (self.windowFlags() & ~Qt.WindowType.WindowType_Mask)
            | Qt.WindowType.ToolTip
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self._fade_ms = self.opacityAni.duration()
        preferences().changed.connect(self._settle_motion)

        # Remove the outer transparent padding reserved for shadow drawing.
        if (layout := self.layout()):
            layout.setContentsMargins(0, 0, 0, 0)
        self.container.setGraphicsEffect(None)  # pyright: ignore[reportArgumentType]

        setCustomStyleSheet(
            self,
            """
            ToolTip {
                background: transparent;
            }

            ToolTip > #container {
                border: none;
                background-color: rgb(249, 249, 249);
                border-radius: 4px;
            }
            """,
            """
            ToolTip {
                background: transparent;
            }

            ToolTip > #container {
                border: none;
                background-color: rgb(43, 43, 43);
                border-radius: 4px;
            }
            """,
        )
        self._relayout_content(text)
        self._adjust_size()

    def _settle_motion(self):
        if preferences().reduced:
            self.opacityAni.stop()
            self.setWindowOpacity(1)

    def showEvent(self, event):
        self.opacityAni.setDuration(0 if preferences().reduced else self._fade_ms)
        super().showEvent(event)

    def hideEvent(self, event):
        self.opacityAni.stop()
        super().hideEvent(event)

    def setText(self, text: str) -> None:
        self._ToolTip__text = text or ""
        self._relayout_content(self._ToolTip__text)
        self._adjust_size()

    def _relayout_content(self, text: str) -> None:
        _fit_tooltip_label(self.label, text or "")

    def _adjust_size(self) -> None:
        """标签尺寸变化后刷新布局缓存，否则 tooltip 仍按旧尺寸显示会裁切。"""
        for layout in (self.container.layout(), self.layout()):
            if layout is not None:
                layout.invalidate()
                layout.activate()
        self.container.adjustSize()
        self.adjustSize()


class _BorderlessToolTipFilter(ToolTipFilter):
    def _createToolTip(self):
        parent = cast(QWidget, self.parent())
        return _BorderlessToolTip(parent.toolTip(), parent.window())


def apply_fluent_tooltip(
    widget: QWidget,
    text: str | None = None,
    *,
    delay: int = 0,
    position: ToolTipPosition = ToolTipPosition.TOP,
) -> ToolTipFilter:
    """为控件启用 qfluentwidgets 风格的 tooltip，并避免重复安装过滤器。"""

    filter_obj = getattr(widget, "_mfw_fluent_tooltip_filter", None)
    if not isinstance(filter_obj, _BorderlessToolTipFilter):
        if isinstance(filter_obj, ToolTipFilter):
            filter_obj.hideToolTip()
            widget.removeEventFilter(filter_obj)

        filter_obj = _BorderlessToolTipFilter(widget, delay, position)
        widget.installEventFilter(filter_obj)
        setattr(widget, "_mfw_fluent_tooltip_filter", filter_obj)

    widget.setToolTip(text or "")
    return filter_obj
