from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, ToolButton
from qfluentwidgets import FluentIcon as FIF

from app.common.fluent_tooltip import apply_fluent_tooltip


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

        layout = QHBoxLayout(self)
        # 调整边距，确保总高度不超过 item 边界
        # 设置固定高度 64px，确保不超过 item 边界
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(12)
        self.setFixedHeight(64)

        # 图标
        self.icon_label = BodyLabel(self)
        self.icon_label.setFixedSize(32, 32)
        self.icon_label.setScaledContents(True)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        if icon_path:
            icon_file = Path(icon_path)
            if icon_file.exists():
                pixmap = QPixmap(str(icon_file))
                if not pixmap.isNull():
                    self.icon_label.setPixmap(
                        pixmap.scaled(
                            32,
                            32,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    )

        # 名称和版本
        text_layout = QVBoxLayout()
        # 调整间距，确保总高度不超过 64px
        # 64px = 上下边距(8+8) + 图标(32) + 文本区域(16) = 64px
        text_layout.setSpacing(2)  # 从 4 调整为 2
        text_layout.setContentsMargins(0, 0, 0, 0)

        self.name_label = BodyLabel(bundle_name, self)
        self.name_label.setStyleSheet("font-weight: bold; font-size: 14px;")
        # 设置固定高度，确保不超过边界
        self.name_label.setFixedHeight(18)  # 14px 字体 + 4px 行高

        # 当前版本
        self.version_label = BodyLabel(bundle_version, self)
        self.version_label.setStyleSheet("font-size: 12px; color: gray;")
        self.version_label.setWordWrap(True)
        # 设置最大高度，防止超出边界
        self.version_label.setMaximumHeight(16)  # 12px 字体 + 4px 行高

        # 最新版本
        self.latest_version_label = BodyLabel("", self)
        self.latest_version_label.setStyleSheet("font-size: 12px; color: #0078d4;")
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
        self.update_button = ToolButton(FIF.SYNC, self)
        self.update_button.setFixedSize(32, 32)
        apply_fluent_tooltip(self.update_button, self.tr("Update bundle"))
        layout.addWidget(self.update_button)
        self.update_log_button = ToolButton(FIF.QUICK_NOTE, self)
        self.update_log_button.setFixedSize(32, 32)
        apply_fluent_tooltip(
            self.update_log_button,
            self.tr("Open update log"),
        )
        layout.addWidget(self.update_log_button)

        # 删除按钮
        self.delete_button = ToolButton(FIF.DELETE, self)
        self.delete_button.setFixedSize(32, 32)
        apply_fluent_tooltip(
            self.delete_button,
            self.tr("Delete bundle"),
        )
        layout.addWidget(self.delete_button)

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def render_update(self, row, *, valid):
        self.update_button.setIcon(FIF.CLOSE if row else FIF.SYNC)
        self.update_button.setEnabled(row.enabled if row else valid)
        self.update_button.setToolTip(row.action if row else self.tr("Update bundle"))
        self.delete_button.setEnabled(row is None)
        self.version_label.setText(row.text if row else self.bundle_version)

    def update_latest_version(self, latest_version: str | None):
        """更新最新版本信息"""
        self.latest_version = latest_version
        if latest_version and latest_version != self.bundle_version:
            # 显示最新版本（蓝色表示有更新）
            self.latest_version_label.setText(
                self.tr("Latest version: {}").format(latest_version)
            )
            self.latest_version_label.setStyleSheet("font-size: 12px; color: #0078d4;")
            self.latest_version_label.show()
        else:
            # 隐藏最新版本标签（已是最新或未检查到）
            self.latest_version_label.setText("")
            self.latest_version_label.hide()
