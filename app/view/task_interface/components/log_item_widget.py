from __future__ import annotations

from dataclasses import dataclass, replace

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import BodyLabel, ScrollArea, ToolTipFilter, ToolTipPosition

from app.widget.visual import CAPTION, PanelCard, accent, alpha, color

THUMBNAIL_SIZE = QSize(54, 54)


@dataclass(frozen=True, slots=True)
class LogItemData:
    level: str
    task_name: str
    # 已经格式化过的文本（可为 HTML）
    message: str
    has_rich_content: bool
    timestamp: str
    image_bytes: bytes | None = None
    thumbnail: QIcon | None = None
    pending_image: object | None = None


def _image(pixels: bytes | None) -> QPixmap:
    pixmap = QPixmap()
    if pixels:
        pixmap.loadFromData(pixels)
    return pixmap


def make_thumbnail(pixels: bytes | None) -> QIcon | None:
    if not pixels:
        return None
    pixmap = _image(pixels)
    if pixmap.isNull():
        return None
    return QIcon(
        pixmap.scaled(
            THUMBNAIL_SIZE,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    )


class LogItemWidget(PanelCard):
    """单条日志条目控件：左预览，右组合布局（等级+任务名 / 信息 / 时间）。"""

    def __init__(
        self,
        data: LogItemData,
        *,
        placeholder_icon: QIcon | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._emphasis = 0.0
        self.setClickEnabled(False)
        self.setBorderRadius(8)
        self._data = data
        self._text_color = None
        self._placeholder_icon = placeholder_icon or QIcon()

        self._preview_button: QToolButton | None = None
        self._level_label = BodyLabel(self._level_text(data.level))
        self._task_label = BodyLabel(data.task_name)
        self._message_label = BodyLabel(data.message)
        self._time_label = BodyLabel(data.timestamp)

        self._build_ui()
        self.set_data(data)

    def highlight(self, value):
        self._emphasis = value
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._emphasis:
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                # Keep the flash at the rim so small timestamps and error text
                # stay legible even with a white accent over two glass layers.
                ink = accent()
                painter.setPen(alpha(ink, 0.45 * self._emphasis))
                painter.setBrush(alpha(ink, 0.02 * self._emphasis))
                painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 7, 7)

    def _build_ui(self) -> None:
        # SimpleCardWidget 内部已有布局，我们需要创建内容容器
        content_widget = QWidget(self)
        root = QHBoxLayout(content_widget)
        root.setContentsMargins(9, 9, 9, 9)
        root.setSpacing(8)

        # 左侧：预览图标（可选）
        self._preview_button = QToolButton(self)
        self._preview_button.setAutoRaise(True)
        self._preview_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._preview_button.setFixedSize(THUMBNAIL_SIZE)
        self._preview_button.setIconSize(THUMBNAIL_SIZE)
        self._preview_button.clicked.connect(self._on_preview_clicked)
        # 使用 qfluentwidgets 的 ToolTipFilter 优化 tooltip 显示
        self._preview_button.installEventFilter(
            ToolTipFilter(self._preview_button, 0, ToolTipPosition.TOP)
        )
        root.addWidget(
            self._preview_button,
            0,
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
        )

        # 两层布局都要用满卡片按实际宽度算出的高度。AlignTop 会把正文
        # 限制在默认宽度下的推荐高度，导致窄栏里换行后的首尾被裁切。
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(3)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)
        top_row.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        # 等级文字：更克制（不使用按钮）
        self._level_label.setStyleSheet("font-size: 11px; font-weight: 700;")
        top_row.addWidget(self._level_label, 0)

        # 任务名
        self._task_label.setStyleSheet("font-weight: 600;")
        top_row.addWidget(self._task_label, 1)

        right.addLayout(top_row)

        # 日志信息
        self._message_label.setWordWrap(True)
        right.addWidget(self._message_label, 0)

        # 时间
        self._time_label.setStyleSheet("font-size: 11px; opacity: 0.75;")
        right.addWidget(self._time_label, 0, Qt.AlignmentFlag.AlignLeft)

        root.addLayout(right, 1)

        # 将内容容器添加到 SimpleCardWidget
        card_layout = QVBoxLayout(self)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.addWidget(content_widget)

    def _level_text(self, level: str) -> str:
        """显示用的日志级别文案；原始级别仍保留在 LogItemData 中供着色使用。"""
        normalized = (level or "INFO").upper()
        labels = {
            "INFO": self.tr("INFO"),
            "WARNING": self.tr("WARNING"),
            "ERROR": self.tr("ERROR"),
            "CRITICAL": self.tr("CRITICAL"),
        }
        return labels.get(normalized, normalized)

    def can_reuse(self) -> bool:
        button = self._preview_button
        return not button or (not button.isDown() and not button.hasFocus())

    def retire(self) -> None:
        """Cancel a press before Qt delivers another event to a removed row."""
        self._preview_button.setDown(False)
        self._preview_button.setIcon(QIcon())
        self._data = replace(
            self._data, image_bytes=None, thumbnail=None, pending_image=None
        )
        self._preview_button.setEnabled(False)
        self.hide()
        self.deleteLater()

    def set_data(
        self, data: LogItemData, *, placeholder_icon: QIcon | None = None
    ) -> None:
        if placeholder_icon is not None:
            self._placeholder_icon = placeholder_icon
        self._data = data
        self._level_label.setText(self._level_text(data.level))
        self._task_label.setText(data.task_name)
        self._message_label.setTextFormat(
            Qt.TextFormat.RichText if data.has_rich_content else Qt.TextFormat.PlainText
        )
        self._message_label.setText(data.message)
        self._time_label.setText(data.timestamp)

        self._update_preview()

    def set_image(self, png: bytes | None, thumbnail: QIcon | None):
        self._data = replace(
            self._data, image_bytes=png, thumbnail=thumbnail, pending_image=None
        )
        self._update_preview()

    def _update_preview(self):
        data = self._data
        if data.thumbnail is not None:
            self._preview_button.setIcon(data.thumbnail)
            self._preview_button.setVisible(True)
            self._preview_button.setEnabled(True)
            self._preview_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._preview_button.setToolTip(self.tr("Click to view full image"))
            return

        self._preview_button.setDown(False)
        self._preview_button.setEnabled(False)
        # 没有图片：显示占位 icon（优先 interface icon，其次应用 icon；都没有则隐藏）
        if not self._placeholder_icon.isNull():
            self._preview_button.setIcon(self._placeholder_icon)
            self._preview_button.setVisible(True)
            self._preview_button.setCursor(Qt.CursorShape.ArrowCursor)
            self._preview_button.setToolTip(self.tr("No image"))
        else:
            self._preview_button.setIcon(QIcon())
            self._preview_button.setToolTip("")
            self._preview_button.setVisible(False)

    @property
    def data(self) -> LogItemData:
        return self._data

    @property
    def level(self) -> str:
        return self._data.level or "INFO"

    def apply_theme(self, *, base_text_color: str, level_color: str) -> None:
        """由外层统一刷新主题色。"""
        timestamp = color(CAPTION).name()
        if self._text_color == (level_color, timestamp):
            return
        self._text_color = (level_color, timestamp)
        # 让等级颜色影响：任务名 / 日志内容 / 等级文字
        # 富文本(HTML)可能自带颜色，这里的 styleSheet 作为兜底色（不会强行覆盖所有 span）
        self._message_label.setStyleSheet(f"color: {level_color};")
        self._task_label.setStyleSheet(f"font-weight: 600; color: {level_color};")
        self._time_label.setStyleSheet(f"font-size: 11px; color: {timestamp};")
        # 等级文字：用颜色区分，不用背景色
        self._level_label.setStyleSheet(
            f"font-size: 11px; font-weight: 700; color: {level_color};"
        )

    def _on_preview_clicked(self) -> None:
        pixmap = _image(self._data.image_bytes)
        if pixmap.isNull():
            return

        dlg = QDialog(self)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.setWindowTitle(self.tr("Log Image"))
        dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowType.WindowMaximizeButtonHint)
        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(12, 12, 12, 12)

        scroll = ScrollArea(dlg)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        label = BodyLabel()
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setPixmap(pixmap)
        scroll.setWidget(label)

        layout.addWidget(scroll, 1)

        # 根据图片尺寸自动调整初始窗口大小（上限：屏幕可用区域的 90%）
        try:
            screen = dlg.screen() or (
                QApplication.primaryScreen() if QApplication.instance() else None
            )
            if screen:
                avail = screen.availableGeometry()
                max_w = int(avail.width() * 0.9)
                max_h = int(avail.height() * 0.9)
                desired_w = min(max_w, max(640, pixmap.width() + 24))
                desired_h = min(max_h, max(420, pixmap.height() + 24))
                dlg.resize(desired_w, desired_h)

                # 大图直接最大化，避免还要手动拉伸
                if pixmap.width() > int(avail.width() * 0.9) or pixmap.height() > int(
                    avail.height() * 0.9
                ):
                    dlg.showMaximized()
                    dlg.exec()
                    return
        except (RuntimeError, ValueError):
            dlg.resize(900, 520)

        dlg.exec()
