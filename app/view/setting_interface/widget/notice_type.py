"""Edit channel settings locally until Fluent's confirmation validation succeeds."""

from uuid import uuid4

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QFormLayout, QHBoxLayout
from qfluentwidgets import (
    BodyLabel,
    CheckBox,
    ComboBox,
    LineEdit,
    PasswordLineEdit,
    PushButton,
    SubtitleLabel,
    SwitchButton,
)

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.utils.logger import logger
from app.utils.notice import send_thread
from app.utils.notice_content import build_simple_message
from app.utils.notice_settings import (
    Channel,
    Timing,
    destination,
    read_values,
    save_channel,
    save_values,
    valid_priority,
    warn_unreadable,
)
from app.widget.dialogs import MessageBoxBase


def _commit(save, *args) -> bool:
    try:
        save(*args)
    except Exception as exc:  # noqa: BLE001 - leave the draft open on any write failure
        logger.warning("Cannot save notification settings (%s)", type(exc).__name__)
        signalBus.info_bar_requested.emit(
            "warning",
            QCoreApplication.translate(
                "BaseNoticeType",
                "Failed to save notification settings. Please try again.",
            ),
        )
        return False
    return True


class BaseNoticeType(MessageBoxBase):
    """One channel form, retaining the original translation contexts."""

    def __init__(self, parent, channel: Channel):
        super().__init__(parent)
        self.channel = channel
        self.testButton = PushButton(self.tr("Test"), self)
        self.testButton.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self.buttonLayout.insertWidget(1, self.testButton, 1)
        self.widget.setMinimumWidth(440)
        self._pending_test = ""
        self.testButton.clicked.connect(self.on_test)
        send_thread.test_finished.connect(self.notice_send_finished)

        values = read_values(channel)
        self._previous_token = values["token"]
        context = f"{channel.name}NoticeType"
        self.inputs = {}
        layout = QFormLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setVerticalSpacing(10)
        port_row = QHBoxLayout() if "port" in values else None
        for field in channel.fields:
            key = field.key
            label = QCoreApplication.translate(context, field.label)
            value = values[key]
            if key == "ssl":
                assert port_row is not None
                control = CheckBox(label, self)
                control.setChecked(bool(value))
                self.inputs[key] = control
                port_row.addWidget(control)
                continue
            if key == "target_type":
                control = ComboBox(self)
                control.addItem(
                    QCoreApplication.translate("OneBotNoticeType", "Private"),
                    userData="private",
                )
                control.addItem(
                    QCoreApplication.translate("OneBotNoticeType", "Group"),
                    userData="group",
                )
                control.setCurrentIndex(
                    max(0, control.findData(str(value).strip().lower()))
                )
            else:
                control = PasswordLineEdit(self) if key == "token" else LineEdit(self)
                control.setText("" if value is None else str(value))
                if key == "priority":
                    control.setPlaceholderText("0-10")
                    control.textChanged.connect(self._validate_priority)
                elif key == "target_id":
                    control.setPlaceholderText(
                        QCoreApplication.translate(
                            "OneBotNoticeType", "QQ or group number"
                        )
                    )
                elif key == "url" and channel.name == "OneBot":
                    control.setPlaceholderText("http://127.0.0.1:5700")
                elif key == "url" and channel.name == "Webhook":
                    control.setPlaceholderText("https://example.com/hook")
            self.inputs[key] = control
            if key == "port":
                assert port_row is not None
                port_row.setSpacing(10)
                port_row.addWidget(control)
                layout.addRow(BodyLabel(label, self), port_row)
            else:
                layout.addRow(BodyLabel(label, self), control)

        self.enabled = SwitchButton(self)
        self.enabled.setChecked(cfg.get(channel.status))
        layout.addRow(
            BodyLabel(QCoreApplication.translate(context, channel.status_label), self),
            self.enabled,
        )
        self.viewLayout.addLayout(layout)
        if channel.name == "Webhook":
            hint = BodyLabel(
                QCoreApplication.translate(
                    "WebhookNoticeType",
                    "POSTs JSON with text, HTML, Markdown, and optional base64 image fields. "
                    "If the endpoint rejects image JSON, MFW retries it as multipart form data. "
                    "Use for custom endpoints; prefer dedicated channels for Gotify/Lark/etc.",
                ),
                self,
            )
            hint.setWordWrap(True)
            self.viewLayout.addWidget(hint)

    def _validate_priority(self, text):
        self.inputs["priority"].setError(not valid_priority(text))

    def _draft(self, *, enabled: bool):
        values = {}
        for key, control in self.inputs.items():
            if key == "ssl":
                values[key] = control.isChecked()
            elif key == "target_type":
                values[key] = control.currentData()
            else:
                values[key] = control.text()
        if enabled and self._previous_token is None and not values["token"]:
            warn_unreadable(self.channel)
            return None
        return destination(self.channel, values, enabled=enabled)

    def validate(self) -> bool:
        enabled = self.enabled.isChecked()
        target = self._draft(enabled=enabled)
        return target is not None and _commit(
            save_channel, target, enabled, self._previous_token
        )

    def on_test(self):
        if self._pending_test:
            return
        target = self._draft(enabled=True)
        if target is None:
            return
        self._pending_test = uuid4().hex
        self.testButton.setEnabled(False)
        try:
            accepted = send_thread.add_task(
                target,
                build_simple_message(self.tr("Test Title"), self.tr("Test Text")),
                request_id=self._pending_test,
            )
        except (RuntimeError, ValueError, OSError) as exc:
            logger.warning("Cannot queue notification test (%s)", type(exc).__name__)
            accepted = False
        if not accepted:
            self.notice_send_finished(self._pending_test)
            signalBus.info_bar_requested.emit(
                "warning", self.tr("Unable to start notification test.")
            )

    def notice_send_finished(self, request_id):
        if request_id == self._pending_test:
            self._pending_test = ""
            self.testButton.setEnabled(True)


class NoticeTimingDialog(MessageBoxBase):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.viewLayout.addWidget(
            SubtitleLabel(self.tr("Notification Timing Settings"), self)
        )
        self.viewLayout.addSpacing(10)
        self.widget.setMinimumWidth(400)
        self.checkboxes = {}
        for timing in Timing:
            checkbox = CheckBox(self.tr(timing.label), self)
            checkbox.setChecked(cfg.get(timing.item))
            self.checkboxes[timing.item] = checkbox
            self.viewLayout.addWidget(checkbox)

    def validate(self) -> bool:
        return _commit(
            save_values,
            {item: box.isChecked() for item, box in self.checkboxes.items()},
        )
