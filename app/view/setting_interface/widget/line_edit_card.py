import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import (
    QIcon,
    QIntValidator,
)
from PySide6.QtWidgets import QHBoxLayout
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import (
    FluentIconBase,
    LineEdit,
    PasswordLineEdit,
    SettingCard,
    ToolButton,
)

from app.desktop.contracts import CdkState, CdkStatus
from app.presentation.updates import cdk_message
from app.view.setting_interface.widget.right_check_primary_push_button import (
    RightCheckPrimaryPushButton,
)
from app.widget.marquee_label import OptionLabel


class LineEditCard(SettingCard):
    """设置中的输入框卡片"""

    def __init__(
        self,
        icon: str | QIcon | FluentIconBase,
        title: str,
        holderText: str = "",
        content=None,
        parent=None,
        is_passwork: bool = False,
        num_only=True,
        button: bool = False,
        button_type: str = "",
        button_text: str = "",
    ):
        """
        初始化输入框卡片。

        :param icon: 图标
        :param title: 标题
        :param holderText: 占位符文本
        :param content: 内容
        :param parent: 父级控件
        :param is_passwork: 是否是密码输入框
        :param num_only: 是否只能输入数字
        :param button: 是否显示按钮
        :param button_type: 按钮类型
        :param button_text: 按钮文本
        """
        super().__init__(icon, title, content, parent)

        if is_passwork:
            self.lineEdit = PasswordLineEdit(self)
        else:
            self.lineEdit = LineEdit(self)
        if button_type == "primary":
            self.button = RightCheckPrimaryPushButton(button_text, self)
        else:
            self.toolbutton = ToolButton(FIF.FOLDER_ADD, self)

        # 设置布局
        self.hBoxLayout.addWidget(self.lineEdit, 0)
        self.hBoxLayout.addSpacing(16)

        if button:
            if button_type == "primary":
                self.hBoxLayout.addWidget(self.button, 0)
            else:
                self.hBoxLayout.addWidget(self.toolbutton, 0)
            self.hBoxLayout.addSpacing(16)
            self.lineEdit.setFixedWidth(300)

        else:
            self.toolbutton.hide()
        # 设置占位符文本

        self.lineEdit.setText(str(holderText))

        # 设置输入限制
        if num_only:
            self.lineEdit.setValidator(QIntValidator())


class MirrorCdkLineEditCard(LineEditCard):
    """专用的 MirrorCDK 密码输入卡片，额外展示剩余时间。"""

    def __init__(
        self,
        icon: str | QIcon | FluentIconBase,
        title: str,
        holderText: str = "",
        content=None,
        parent=None,
        button_text: str | None = None,
    ):
        super().__init__(
            icon,
            title,
            holderText=holderText,
            content=content,
            parent=parent,
            is_passwork=True,
            num_only=False,
            button=True,
            button_type="primary",
            button_text=button_text or "",
        )

        self.button.setText(button_text or self.tr("About Mirror"))
        # A long RID must not push the password field over the About button.
        self.bodyLabel = OptionLabel(parent=self)
        self.vBoxLayout.removeWidget(self.titleLabel)
        heading = QHBoxLayout()
        heading.setSpacing(12)
        heading.addWidget(self.titleLabel)
        heading.addWidget(self.bodyLabel, 1)
        self.vBoxLayout.insertLayout(0, heading)
        self.contentLabel.setWordWrap(True)
        self.vBoxLayout.setAlignment(self.contentLabel, Qt.AlignmentFlag.AlignVCenter)
        self.hBoxLayout.setAlignment(Qt.AlignmentFlag(0))
        # Give the text column the space reserved by SettingCard's trailing spacer.
        self.hBoxLayout.setStretchFactor(self.vBoxLayout, 1)
        self.hBoxLayout.setStretch(self.hBoxLayout.indexOf(self.lineEdit) - 1, 0)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._refresh_remaining_time)
        self._timer.start()
        self._status = None
        self._expiry = None
        self._refresh_remaining_time()

    def show_status(self, status: CdkStatus | None, expiry=None):
        self._status = status
        self._expiry = status.expires if status else expiry
        self._refresh_remaining_time()

    def _refresh_remaining_time(self):
        # Rendering a countdown must never mutate saved settings or credentials.
        status = self._status
        color = "#9da3ad"
        label_text = cdk_message(status) or self.tr("Unknown")
        if status and status.state not in (
            CdkState.UNKNOWN,
            CdkState.UNSET,
            CdkState.VALID,
        ):
            color = "#f03e3e"
        elif isinstance(self._expiry, int) and self._expiry > 0:
            remaining = self._expiry - int(time.time())
            if remaining <= 0:
                label_text = self.tr("Expired")
                color = "#f03e3e"
            else:
                label_text = self.tr("Remaining time: ") + self._format_remaining_time(
                    remaining
                )
                color = self._color_for_remaining(remaining)
        elif status and status.state == CdkState.VALID:
            color = "#40c057"

        style = f"color: {color};"
        if self.bodyLabel.styleSheet() != style:
            self.bodyLabel.setStyleSheet(style)
        if self.bodyLabel.text() != label_text:
            self.bodyLabel.setText(label_text)
            self.bodyLabel.setToolTip(label_text)
            self.bodyLabel.setAccessibleName(label_text)

    def _format_remaining_time(self, delta_seconds: int) -> str:
        units = (
            (365 * 24 * 3600, self.tr("year")),
            (24 * 3600, self.tr("day")),
            (3600, self.tr("hour")),
            (60, self.tr("minute")),
            (1, self.tr("second")),
        )
        for unit_seconds, unit_label in units:
            if delta_seconds >= unit_seconds:
                amount = delta_seconds // unit_seconds
                return f"{amount} {unit_label}"
        return self.tr("Less than a second")

    def _color_for_remaining(self, remaining_seconds: int) -> str:
        if remaining_seconds >= 7 * 24 * 3600:
            return "#40c057"
        if remaining_seconds >= 24 * 3600:
            return "#f59f00"
        return "#f03e3e"
