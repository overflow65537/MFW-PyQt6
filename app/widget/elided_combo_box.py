"""窄栏下拉框。

qfluentwidgets 的 ``ComboBox`` 会按当前文本宽度决定最小宽度，在选项栏这类窄栏里
既会把输入框撑出可视区域，也会在空间不足时让文字被右侧箭头硬裁掉。这里保留完整
文案（``text()`` / ``currentText()`` 仍是原文），只把实际绘制的文本按可用宽度加省略号，
并在悬停时通过 tooltip 显示全文。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QPushButton, QWidget
from qfluentwidgets import ComboBox


class ElidedComboBox(ComboBox):
    """显示文本放不下时加省略号，而不是被右侧箭头裁掉的下拉框。"""

    TEXT_RIGHT_GAP = 34  # 右侧箭头与内边距
    MINIMUM_WIDTH = 100

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._full_text = ""
        self._eliding = False

    def setText(self, text: str) -> None:
        self._full_text = text
        self._apply_elided_text()

    def text(self) -> str:
        return self._full_text

    def minimumSizeHint(self) -> QSize:
        # 绘制用的省略文本会随宽度变化；最小宽度不能跟着当前省略结果锁死，
        # 否则布局无法把控件缩窄来触发重新省略。
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), self.MINIMUM_WIDTH), hint.height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_elided_text()

    def _apply_elided_text(self) -> None:
        if self._eliding:
            return
        self._eliding = True
        try:
            available = max(0, self.width() - self.TEXT_RIGHT_GAP)
            elided = self.fontMetrics().elidedText(
                self._full_text, Qt.TextElideMode.ElideRight, available
            )
            if QPushButton.text(self) != elided:
                QPushButton.setText(self, elided)
            self.setToolTip(self._full_text if elided != self._full_text else "")
        finally:
            self._eliding = False


__all__ = ["ElidedComboBox"]
