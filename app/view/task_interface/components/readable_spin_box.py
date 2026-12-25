"""数字框文本区修复。

qfluentwidgets 的 ``SpinBox`` 用 ``setButtonSymbols(NoButtons)`` 隐藏原生上下箭头，
再由自己的按钮画箭头。在当前 Qt 的 QStyleSheetStyle 下，``NoButtons`` 叠加带右侧
``padding`` 的样式会把内部 ``QLineEdit`` 宽度算成 1px，数字完全看不见（窄栏里尤其
明显，表现为“空框 + 两个箭头”）。

这里改为保留原生按钮符号让样式表算出完整文本区，再用自定义样式把原生按钮压成
0 尺寸（视觉上仍只有 qfluentwidgets 自带的上下箭头），并给文本留出左右内边距。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import QSpinBox, QWidget
from qfluentwidgets import SpinBox
from qfluentwidgets.common.style_sheet import setCustomStyleSheet

_HIDE_NATIVE_BUTTONS_QSS = """
QSpinBox::up-button, QSpinBox::down-button {
    width: 0px;
    height: 0px;
    border: none;
    background: transparent;
}
"""


class ReadableSpinBox(SpinBox):
    """始终能看清当前数字的 SpinBox。"""

    TEXT_LEFT_GAP = 10
    TEXT_RIGHT_GAP = 80

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setButtonSymbols(QSpinBox.ButtonSymbols.UpDownArrows)
        setCustomStyleSheet(
            self, _HIDE_NATIVE_BUTTONS_QSS, _HIDE_NATIVE_BUTTONS_QSS
        )
        self.lineEdit().setTextMargins(
            self.TEXT_LEFT_GAP, 0, self.TEXT_RIGHT_GAP, 0
        )


__all__ = ["ReadableSpinBox"]
