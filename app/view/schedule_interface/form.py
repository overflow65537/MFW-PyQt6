from __future__ import annotations

import sys
from datetime import datetime

from PySide6.QtCore import QCoreApplication, QDateTime, QSignalBlocker, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QButtonGroup,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CheckBox,
    ComboBox,
    DatePicker,
    RadioButton,
    SpinBox,
    TimePicker,
    ZhDatePicker,
)

from app.common.config import Language, cfg
from app.common.fluent_form import form_label
from app.common.fluent_tooltip import apply_fluent_tooltip
from app.desktop.facade.schedule_facade import (
    SCHEDULE_DAILY,
    SCHEDULE_MONTHLY,
    SCHEDULE_SINGLE,
    SCHEDULE_WEEKLY,
)
from app.presentation.schedule import ScheduleDraft
from app.utils.admin_check import is_admin
from app.widget.elided_combo_box import ElidedComboBox
from app.widget.motion import CONTENT_MS, Transition
from app.widget.visual import (
    SECONDARY,
    PanelCard,
    PrimaryAction,
    SectionTitle,
    accent,
    alpha,
    set_text_color,
)


class _TimingDetails(QWidget):
    """A brief tint behind just the fields that were replaced."""

    def __init__(self):
        super().__init__()
        self.emphasis = Transition(self)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.emphasis.value:
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(alpha(accent(), 0.09 * self.emphasis.value))
                painter.drawRoundedRect(self.rect(), 5, 5)


class ScheduleDateTimeInput(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        # The other supported locales use the same 年/月/日 order and suffixes.
        picker = (
            DatePicker if cfg.get(cfg.language) == Language.ENGLISH else ZhDatePicker
        )
        self.date_picker = picker(self)
        self.date_picker.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )

        self.time_picker = TimePicker(self)
        self.time_picker.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )

        layout.addWidget(self.date_picker)
        layout.addWidget(self.time_picker)

    def dateTime(self) -> datetime:
        qdate = self.date_picker.getDate()
        qtime = self.time_picker.getTime()
        return datetime(  # noqa: DTZ001 - the OS trigger takes local calendar fields
            qdate.year(),
            qdate.month(),
            qdate.day(),
            qtime.hour(),
            qtime.minute(),
        )

    def setDateTime(self, qdatetime: QDateTime) -> None:
        self.date_picker.setDate(qdatetime.date())
        self.time_picker.setTime(qdatetime.time())


class ScheduleForm(PanelCard):
    def __init__(self, supports_disabled, parent=None):
        super().__init__(parent)
        self.supports_disabled = supports_disabled
        self._initialized = False
        self._build()
        self.trigger_group.buttonClicked.connect(self._switch_schedule_detail)

    def configure(self, choices):
        previous = self.config_selector.currentData()
        with QSignalBlocker(self.config_selector):
            self.config_selector.clear()
            for key, name in choices.items():
                self.config_selector.addItem(name, userData=key)
            if self._initialized:
                self.config_selector.setCurrentIndex(
                    self.config_selector.findData(previous)
                )
            self._initialized = True

    def draft(self):
        selection = self.trigger_group.checkedId()
        kind = self._trigger_types[selection][1]
        start = {
            SCHEDULE_SINGLE: self.single_datetime,
            SCHEDULE_DAILY: self.daily_datetime,
            SCHEDULE_WEEKLY: self.weekly_datetime,
            SCHEDULE_MONTHLY: self.monthly_datetime,
        }[kind]
        return ScheduleDraft(
            self.config_selector.currentData() or "",
            kind,
            start.dateTime(),
            interval=(
                self.daily_interval_spin
                if kind == SCHEDULE_DAILY
                else self.weekly_interval_spin
            ).value(),
            weekdays=tuple(
                i
                for i, check in enumerate(self.weekday_checkboxes)
                if check.isChecked()
            ),
            month=self.monthly_month_combo.currentData(),
            day=self.monthly_day_combo.currentData(),
            use_ordinal=self.monthly_use_ordinal_checkbox.isChecked(),
            ordinal=self.monthly_ordinal_combo.currentData(),
            weekday=self.monthly_weekday_combo.currentData(),
            force_start=self.force_checkbox.isChecked(),
            reuse_existing=self.reuse_existing_checkbox.isChecked(),
            run_elevated=self.elevated_checkbox.isChecked(),
            enabled=self.enabled_checkbox.isChecked(),
        )

    def _make_form_layout(self) -> QFormLayout:
        form = QFormLayout()
        form.setLabelAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(10)
        return form

    def _schedule_info_text(self) -> str:
        if sys.platform == "win32":
            service = QCoreApplication.translate(
                "ScheduleInterface",
                "Windows Task Scheduler can start MFW when it is closed.",
            )
        elif sys.platform == "darwin" or sys.platform.startswith("linux"):
            service = QCoreApplication.translate(
                "ScheduleInterface", "Your crontab can start MFW when it is closed."
            )
        else:
            return QCoreApplication.translate(
                "ScheduleInterface", "System scheduling is unavailable."
            )
        policy = QCoreApplication.translate(
            "ScheduleInterface",
            "If MFW is open, scheduled runs are skipped by default. "
            "Reuse existing process sends the request to the open instance. "
            "Force start can stop running tasks.",
        )
        return f"{service}\n{policy}"

    def _build(self):
        card_layout = QVBoxLayout(self)
        card_layout.setSpacing(16)

        title = SectionTitle(
            QCoreApplication.translate("ScheduleInterface", "Add schedule")
        )
        title.setStyleSheet("font-weight: 600; font-size: 16px;")
        card_layout.addWidget(title)

        info_label = CaptionLabel(self._schedule_info_text())
        set_text_color(info_label, SECONDARY)
        info_label.setWordWrap(True)
        card_layout.addWidget(info_label)

        config_form = self._make_form_layout()
        self.config_selector = ElidedComboBox()
        self.config_selector.setPlaceholderText(
            QCoreApplication.translate("ScheduleInterface", "Select configuration")
        )
        self.config_selector.setMinimumWidth(280)
        config_form.addRow(
            form_label(
                QCoreApplication.translate("ScheduleInterface", "Configuration")
            ),
            self.config_selector,
        )
        card_layout.addLayout(config_form)

        type_label = BodyLabel(
            QCoreApplication.translate("ScheduleInterface", "Trigger type")
        )
        type_label.setStyleSheet("font-weight: 600;")
        card_layout.addWidget(type_label)

        self.trigger_group = QButtonGroup(self)
        self._trigger_types = (
            (
                QCoreApplication.translate("ScheduleInterface", "Single"),
                SCHEDULE_SINGLE,
            ),
            (QCoreApplication.translate("ScheduleInterface", "Daily"), SCHEDULE_DAILY),
            (
                QCoreApplication.translate("ScheduleInterface", "Weekly"),
                SCHEDULE_WEEKLY,
            ),
            (
                QCoreApplication.translate("ScheduleInterface", "Monthly"),
                SCHEDULE_MONTHLY,
            ),
        )
        trigger_row = QHBoxLayout()
        trigger_row.setSpacing(16)
        for idx, (label, _) in enumerate(self._trigger_types):
            radio = RadioButton(label)
            self.trigger_group.addButton(radio, idx)
            trigger_row.addWidget(radio)
        trigger_row.addStretch()
        card_layout.addLayout(trigger_row)

        timing_label = BodyLabel(
            QCoreApplication.translate("ScheduleInterface", "Timing")
        )
        timing_label.setStyleSheet("font-weight: 600;")
        card_layout.addWidget(timing_label)

        self.detail_container = _TimingDetails()
        self.detail_layout = QVBoxLayout(self.detail_container)
        self.detail_layout.setContentsMargins(0, 0, 0, 0)
        self.detail_layout.setSpacing(0)
        self._detail_pages = [
            self._build_single_trigger_widget(),
            self._build_daily_trigger_widget(),
            self._build_weekly_trigger_widget(),
            self._build_monthly_trigger_widget(),
        ]
        for page in self._detail_pages:
            self.detail_layout.addWidget(page)
            page.hide()
        card_layout.addWidget(self.detail_container)

        button = self.trigger_group.button(0)
        if button:
            button.setChecked(True)
        self._switch_schedule_detail()

        control_layout = QHBoxLayout()
        control_layout.setSpacing(24)
        self.force_checkbox = CheckBox(
            QCoreApplication.translate("ScheduleInterface", "Force start")
        )
        self.reuse_existing_checkbox = CheckBox(
            QCoreApplication.translate("ScheduleInterface", "Reuse existing process")
        )
        self.elevated_checkbox = CheckBox(
            QCoreApplication.translate("ScheduleInterface", "Run as administrator")
        )
        if not is_admin():
            self.elevated_checkbox.setEnabled(False)
            apply_fluent_tooltip(
                self.elevated_checkbox,
                QCoreApplication.translate(
                    "ScheduleInterface", "Requires administrator privileges to enable"
                ),
            )
        self.enabled_checkbox = CheckBox(
            QCoreApplication.translate("ScheduleInterface", "Enabled")
        )
        self.enabled_checkbox.setChecked(True)
        self.enabled_checkbox.setVisible(self.supports_disabled)
        control_layout.addWidget(self.force_checkbox)
        control_layout.addWidget(self.reuse_existing_checkbox)
        control_layout.addWidget(self.elevated_checkbox)
        control_layout.addWidget(self.enabled_checkbox)
        control_layout.addStretch()
        card_layout.addLayout(control_layout)

        self.add_button = PrimaryAction(
            QCoreApplication.translate("ScheduleInterface", "Add schedule")
        )
        self.add_button.setFixedHeight(36)
        card_layout.addWidget(self.add_button)

    def _make_interval_spin(self, maximum: int) -> SpinBox:
        """创建间隔数字框。

        这里刻意不限制宽度：qfluentwidgets 的 SpinBox 为右侧两个箭头按钮在
        QSS 里预留了 ``padding: 0 80px 0 10px``，宽度不足时数字会被裁掉
        （此前固定成 96px，文本区只剩十几像素，界面上看起来就是一个没有数字
        的空框）。交给 sizeHint 决定，它已经把这部分内边距算进去了。
        """
        spin = SpinBox()
        spin.setRange(1, maximum)
        spin.setValue(1)
        return spin

    def _build_datetime_control(self) -> ScheduleDateTimeInput:
        datetime_input = ScheduleDateTimeInput()
        datetime_input.setDateTime(self._default_qdatetime())
        return datetime_input

    def _default_qdatetime(self) -> QDateTime:
        return QDateTime.currentDateTime().addSecs(60)

    def _build_single_trigger_widget(self) -> QWidget:
        widget = QWidget()
        layout = self._make_form_layout()
        widget.setLayout(layout)

        self.single_datetime = self._build_datetime_control()
        layout.addRow(
            form_label(QCoreApplication.translate("ScheduleInterface", "Start")),
            self.single_datetime,
        )
        return widget

    def _build_daily_trigger_widget(self) -> QWidget:
        widget = QWidget()
        layout = self._make_form_layout()
        widget.setLayout(layout)

        self.daily_datetime = self._build_datetime_control()
        self.daily_interval_spin = self._make_interval_spin(365)

        interval_row = QHBoxLayout()
        interval_row.setContentsMargins(0, 0, 0, 0)
        interval_row.setSpacing(8)
        interval_row.addWidget(self.daily_interval_spin)
        interval_row.addWidget(
            BodyLabel(QCoreApplication.translate("ScheduleInterface", "days"))
        )
        interval_row.addStretch()

        interval_widget = QWidget()
        interval_widget.setLayout(interval_row)

        layout.addRow(
            form_label(QCoreApplication.translate("ScheduleInterface", "Start")),
            self.daily_datetime,
        )
        layout.addRow(
            form_label(QCoreApplication.translate("ScheduleInterface", "Every")),
            interval_widget,
        )
        return widget

    def _build_weekly_trigger_widget(self) -> QWidget:
        widget = QWidget()
        outer = QVBoxLayout(widget)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)

        form = self._make_form_layout()
        self.weekly_datetime = self._build_datetime_control()
        self.weekly_interval_spin = self._make_interval_spin(52)

        interval_row = QHBoxLayout()
        interval_row.setContentsMargins(0, 0, 0, 0)
        interval_row.setSpacing(8)
        interval_row.addWidget(self.weekly_interval_spin)
        interval_row.addWidget(
            BodyLabel(QCoreApplication.translate("ScheduleInterface", "weeks"))
        )
        interval_row.addStretch()
        interval_widget = QWidget()
        interval_widget.setLayout(interval_row)

        form.addRow(
            form_label(QCoreApplication.translate("ScheduleInterface", "Start")),
            self.weekly_datetime,
        )
        form.addRow(
            form_label(QCoreApplication.translate("ScheduleInterface", "Every")),
            interval_widget,
        )
        outer.addLayout(form)

        weekday_label = BodyLabel(
            QCoreApplication.translate("ScheduleInterface", "Weekdays")
        )
        weekday_label.setStyleSheet("font-weight: 600;")
        outer.addWidget(weekday_label)
        outer.addLayout(self._build_weekday_grid())
        return widget

    def _build_monthly_trigger_widget(self) -> QWidget:
        widget = QWidget()
        outer = QVBoxLayout(widget)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)

        form = self._make_form_layout()
        self.monthly_datetime = self._build_datetime_control()
        form.addRow(
            form_label(QCoreApplication.translate("ScheduleInterface", "Start")),
            self.monthly_datetime,
        )

        self.monthly_month_combo = ComboBox()
        self.monthly_month_combo.addItem(
            QCoreApplication.translate("ScheduleInterface", "Every month"), userData=0
        )
        for month, label in enumerate(
            (
                QCoreApplication.translate("ScheduleInterface", "January"),
                QCoreApplication.translate("ScheduleInterface", "February"),
                QCoreApplication.translate("ScheduleInterface", "March"),
                QCoreApplication.translate("ScheduleInterface", "April"),
                QCoreApplication.translate("ScheduleInterface", "May"),
                QCoreApplication.translate("ScheduleInterface", "June"),
                QCoreApplication.translate("ScheduleInterface", "July"),
                QCoreApplication.translate("ScheduleInterface", "August"),
                QCoreApplication.translate("ScheduleInterface", "September"),
                QCoreApplication.translate("ScheduleInterface", "October"),
                QCoreApplication.translate("ScheduleInterface", "November"),
                QCoreApplication.translate("ScheduleInterface", "December"),
            ),
            1,
        ):
            self.monthly_month_combo.addItem(label, userData=month)
        form.addRow(
            form_label(QCoreApplication.translate("ScheduleInterface", "Month")),
            self.monthly_month_combo,
        )

        self.monthly_day_combo = ComboBox()
        for day in range(1, 32):
            self.monthly_day_combo.addItem(str(day), userData=day)
        form.addRow(
            form_label(QCoreApplication.translate("ScheduleInterface", "Day")),
            self.monthly_day_combo,
        )
        outer.addLayout(form)

        self.monthly_use_ordinal_checkbox = CheckBox(
            QCoreApplication.translate("ScheduleInterface", "Use ordinal weekday")
        )
        self.monthly_use_ordinal_checkbox.setChecked(False)
        outer.addWidget(self.monthly_use_ordinal_checkbox)

        ordinal_form = self._make_form_layout()
        self.monthly_ordinal_combo = ComboBox()
        for label, idx in (
            (QCoreApplication.translate("ScheduleInterface", "First"), 0),
            (QCoreApplication.translate("ScheduleInterface", "Second"), 1),
            (QCoreApplication.translate("ScheduleInterface", "Third"), 2),
            (QCoreApplication.translate("ScheduleInterface", "Fourth"), 3),
            (QCoreApplication.translate("ScheduleInterface", "Last"), 4),
        ):
            self.monthly_ordinal_combo.addItem(label, userData=idx)
        self.monthly_weekday_combo = ComboBox()
        for idx, label in enumerate(
            (
                QCoreApplication.translate("ScheduleInterface", "Monday"),
                QCoreApplication.translate("ScheduleInterface", "Tuesday"),
                QCoreApplication.translate("ScheduleInterface", "Wednesday"),
                QCoreApplication.translate("ScheduleInterface", "Thursday"),
                QCoreApplication.translate("ScheduleInterface", "Friday"),
                QCoreApplication.translate("ScheduleInterface", "Saturday"),
                QCoreApplication.translate("ScheduleInterface", "Sunday"),
            )
        ):
            self.monthly_weekday_combo.addItem(label, userData=idx)
        self.monthly_ordinal_combo.setEnabled(False)
        self.monthly_weekday_combo.setEnabled(False)

        self._ordinal_form_widget = QWidget()
        self._ordinal_form_widget.setLayout(ordinal_form)
        ordinal_form.addRow(
            form_label(QCoreApplication.translate("ScheduleInterface", "Ordinal")),
            self.monthly_ordinal_combo,
        )
        ordinal_form.addRow(
            form_label(QCoreApplication.translate("ScheduleInterface", "Weekday")),
            self.monthly_weekday_combo,
        )
        self._ordinal_form_widget.setVisible(False)
        outer.addWidget(self._ordinal_form_widget)

        self.monthly_use_ordinal_checkbox.stateChanged.connect(
            self._on_monthly_ordinal_toggled
        )
        self._on_monthly_ordinal_toggled(self.monthly_use_ordinal_checkbox.checkState())
        return widget

    def _build_weekday_grid(self) -> QGridLayout:
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        self.weekday_checkboxes: list[CheckBox] = []
        weekdays = (
            QCoreApplication.translate("ScheduleInterface", "Monday"),
            QCoreApplication.translate("ScheduleInterface", "Tuesday"),
            QCoreApplication.translate("ScheduleInterface", "Wednesday"),
            QCoreApplication.translate("ScheduleInterface", "Thursday"),
            QCoreApplication.translate("ScheduleInterface", "Friday"),
            QCoreApplication.translate("ScheduleInterface", "Saturday"),
            QCoreApplication.translate("ScheduleInterface", "Sunday"),
        )
        for idx, label in enumerate(weekdays):
            cb = CheckBox(label)
            if idx == 0:
                cb.setChecked(True)
            self.weekday_checkboxes.append(cb)
            row = idx // 4
            col = idx % 4
            grid.addWidget(cb, row, col)
        return grid

    def _on_monthly_ordinal_toggled(self, _: Qt.CheckState) -> None:
        use_ordinal = self.monthly_use_ordinal_checkbox.isChecked()
        self.monthly_ordinal_combo.setEnabled(use_ordinal)
        self.monthly_weekday_combo.setEnabled(use_ordinal)
        self.monthly_day_combo.setEnabled(not use_ordinal)
        self._ordinal_form_widget.setVisible(use_ordinal)

    def _switch_schedule_detail(self) -> None:
        index = self.trigger_group.checkedId()
        index = max(index, 0)
        changed = self._detail_pages[index].isHidden()
        for page_index, page in enumerate(self._detail_pages):
            page.setVisible(page_index == index)
        if changed:
            self.detail_container.emphasis.to(0, CONTENT_MS, start=1)
