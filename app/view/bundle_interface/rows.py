from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel
from qfluentwidgets import FluentIcon as FIF

from app.common.fluent_tooltip import apply_fluent_tooltip
from app.widget.download_progress import ProgressFill
from app.widget.motion import CONTENT_MS, Transition
from app.widget.visual import (
    INFO,
    SECONDARY,
    ActionButton,
    SectionIcon,
    SectionTitle,
    accent,
    alpha,
    color,
    set_text_color,
)


class BundleListItem(QWidget):
    """Bundle 列表项组件"""

    def __init__(
        self,
        bundle_name: str,
        bundle_version: str,
        icon_path: str | None,
        parent=None,
    ):
        super().__init__(parent)
        self.bundle_name = bundle_name
        self.bundle_version = bundle_version
        self.latest_version: str | None = None
        self._row = None
        self._valid = None
        self.selection = Transition(self)
        self.progress = ProgressFill(self)

        layout = QHBoxLayout(self)
        # 调整边距，确保总高度不超过 item 边界
        # 设置固定高度 64px，确保不超过 item 边界
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(12)
        self.setFixedHeight(64)

        # 图标
        icon = (
            QPixmap(icon_path) if icon_path and Path(icon_path).is_file() else QPixmap()
        )
        if icon.isNull():
            self.icon_label = SectionIcon(FIF.FOLDER, self)
        else:
            self.icon_label = BodyLabel(self)
            self.icon_label.setScaledContents(True)
            self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.icon_label.setPixmap(
                icon.scaled(
                    32,
                    32,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        self.icon_label.setFixedSize(32, 32)

        text_layout = QVBoxLayout()
        # 调整间距，确保总高度不超过 64px
        # 64px = 上下边距(8+8) + 图标(32) + 文本区域(16) = 64px
        text_layout.setSpacing(2)  # 从 4 调整为 2
        text_layout.setContentsMargins(0, 0, 0, 0)

        self.name_label = SectionTitle(bundle_name, self)
        self.name_label.setToolTip(bundle_name)
        self.name_label.setStyleSheet("font-weight: bold; font-size: 14px;")
        # 设置固定高度，确保不超过边界
        self.name_label.setFixedHeight(18)  # 14px 字体 + 4px 行高

        # 当前版本
        self.version_label = BodyLabel(bundle_version, self)
        set_text_color(self.version_label, SECONDARY)
        self.version_label.setStyleSheet(
            f"font-size: 12px; color: {color(SECONDARY).name()};"
        )
        self.version_label.setWordWrap(True)
        # 设置最大高度，防止超出边界
        self.version_label.setMaximumHeight(16)  # 12px 字体 + 4px 行高

        # 最新版本
        self.latest_version_label = BodyLabel("", self)
        set_text_color(self.latest_version_label, INFO)
        self.latest_version_label.setStyleSheet(
            f"font-size: 12px; color: {color(INFO).name()};"
        )
        self.latest_version_label.setWordWrap(True)
        self.latest_version_label.setMaximumHeight(16)  # 12px 字体 + 4px 行高
        self.latest_version_label.hide()  # 初始状态隐藏

        text_layout.addWidget(self.name_label)
        text_layout.addWidget(self.version_label)
        text_layout.addWidget(self.latest_version_label)

        layout.addWidget(self.icon_label)
        layout.addLayout(text_layout)
        layout.addStretch()

        # 查看更新日志按钮
        self.update_button = ActionButton(FIF.SYNC, self)
        self.update_button.setFixedSize(32, 32)
        apply_fluent_tooltip(self.update_button, self.tr("Update bundle"))
        layout.addWidget(self.update_button)
        self.update_log_button = ActionButton(FIF.QUICK_NOTE, self)
        self.update_log_button.setFixedSize(32, 32)
        apply_fluent_tooltip(
            self.update_log_button,
            self.tr("Open update log"),
        )
        layout.addWidget(self.update_log_button)

        # 删除按钮
        self.delete_button = ActionButton(FIF.DELETE, self)
        self.delete_button.setFixedSize(32, 32)
        apply_fluent_tooltip(
            self.delete_button,
            self.tr("Delete bundle"),
        )
        layout.addWidget(self.delete_button)

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.selection.value and not self.progress.goal:
            return
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if self.selection.value:
                painter.setBrush(alpha(accent(), 0.065 * self.selection.value))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRoundedRect(self.rect().adjusted(4, 2, -4, -2), 6, 6)
            if self.progress.goal:
                self.progress.draw(
                    painter, QRectF(12, self.height() - 4, self.width() - 24, 2)
                )

    def set_selected(self, selected):
        if not selected and self.selection.goal:
            self.selection.to(0, start=0)
        elif selected:
            self.selection.to(1, CONTENT_MS)

    def render_update(self, row, *, valid):
        if (self._row, self._valid) == (row, valid):
            return
        previous = self._row
        self._row, self._valid = row, valid
        if bool(previous) != bool(row):
            self.update_button.setIcon(FIF.CLOSE if row else FIF.SYNC)
        self.update_button.setEnabled(row.enabled if row else valid)
        self.update_button.setToolTip(row.action if row else self.tr("Update bundle"))
        self.delete_button.setEnabled(row is None)
        self.version_label.setText(row.text if row else self.bundle_version)
        if row and row.progress.active and not row.progress.cancelling:
            state = row.progress
            new_target = (
                previous is not None and previous.progress.target != state.target
            )
            self.progress.report(state.received, state.total, reset=new_target)
        else:
            self.progress.report(0, 0)

    def update_latest_version(self, latest_version: str | None):
        """更新最新版本信息"""
        if self.latest_version == latest_version:
            return
        self.latest_version = latest_version
        if latest_version and latest_version != self.bundle_version:
            # 显示最新版本（蓝色表示有更新）
            self.latest_version_label.setText(
                self.tr("Latest version: {}").format(latest_version)
            )
            self.latest_version_label.show()
        else:
            # 隐藏最新版本标签（已是最新或未检查到）
            self.latest_version_label.setText("")
            self.latest_version_label.hide()
