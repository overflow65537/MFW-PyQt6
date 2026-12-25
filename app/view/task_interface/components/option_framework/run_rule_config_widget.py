"""运行规则配置页（schema v2）。

界面只表达两件事：每个周期最多运行几次（周期限次），或哪些时段允许 / 禁止运行
（时段限制）。所有摘要、状态与校验都调用与执行期相同的求值器，不另写一套判断。
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any, Callable, Dict, Optional

from PySide6.QtCore import QTime, Qt, Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    LineEdit,
    SegmentedWidget,
    SimpleCardWidget,
    SwitchButton,
    TimePicker,
)

from app.common.fluent_form import form_label
from app.view.task_interface.components.elided_combo_box import ElidedComboBox
from app.view.task_interface.components.readable_spin_box import ReadableSpinBox
from app.core.run_rule import (
    CODE_INVALID_RULE,
    CODE_QUOTA_AVAILABLE,
    DEFAULT_CRON_EXPRESSION,
    PERIOD_DAILY,
    PERIOD_MONTHLY,
    PERIOD_WEEKLY,
    RULE_QUOTA,
    RULE_WINDOW,
    SOURCE_CRON,
    SOURCE_PERIODIC,
    WITHIN_ALLOW,
    WITHIN_BLOCK,
    RunRuleDecision,
    cron_problem,
    default_notify,
    default_rule,
    default_run_rule_config,
    default_state,
    evaluate_run_rule,
    first_cron_fire_of_day,
    next_cron_fire,
    normalize_at,
    normalize_run_rule_config,
    normalize_state,
    parse_at,
    window_duration_minutes,
)

TIME_PICKER_COLUMN_WIDTH = 64


class RunRuleConfigWidget(QWidget):
    """每个普通任务的「运行规则」配置页。"""

    config_changed = Signal(dict)

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        now_provider: Optional[Callable[[], datetime]] = None,
    ):
        super().__init__(parent)
        self._config: Dict[str, Any] = deepcopy(default_run_rule_config())
        self._state: Dict[str, Any] = default_state()
        self._updating = False
        self.now_provider = now_provider
        self._build_ui()
        self._bind_signals()
        self.set_config(self._config, emit=False)

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(12)

        title = BodyLabel(self.tr("Run Rule"))
        title.setAlignment(Qt.AlignmentFlag.AlignLeft)
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.main_layout.addWidget(title)

        self.intro_label = CaptionLabel(
            self.tr(
                "The run rule only decides whether a task is allowed to run when it is triggered. It never starts a task by itself. For timed launches, use Schedule."
            )
        )
        self.intro_label.setWordWrap(True)
        self.main_layout.addWidget(self.intro_label)

        enable_row = QHBoxLayout()
        enable_row.setContentsMargins(0, 0, 0, 0)
        self.enable_label = self._row_label(self.tr("Enable run rule"))
        self.enable_switch = SwitchButton(self)
        self.enable_switch.setOnText(self.tr("Enabled"))
        self.enable_switch.setOffText(self.tr("Disabled"))
        enable_row.addWidget(self.enable_label)
        enable_row.addStretch()
        enable_row.addWidget(self.enable_switch)
        self.main_layout.addLayout(enable_row)

        self.summary_label = BodyLabel("")
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet("font-weight: 600;")
        self.main_layout.addWidget(self.summary_label)

        self.notice_label = CaptionLabel("")
        self.notice_label.setWordWrap(True)
        self.notice_label.setStyleSheet("color: #c19c00;")
        self.notice_label.setVisible(False)
        self.main_layout.addWidget(self.notice_label)

        self.config_container = QWidget(self)
        self.config_layout = QVBoxLayout(self.config_container)
        self.config_layout.setContentsMargins(0, 0, 0, 0)
        self.config_layout.setSpacing(10)
        self.main_layout.addWidget(self.config_container)

        self.rule_type_label = self._row_label(self.tr("Rule type"))
        self.config_layout.addWidget(self.rule_type_label)
        self.rule_type_switch = SegmentedWidget(self.config_container)
        self.rule_type_switch.addItem("quota", self.tr("Period quota"))
        self.rule_type_switch.addItem("window", self.tr("Time window"))
        self.config_layout.addWidget(self.rule_type_switch)

        self.form_widget = QWidget(self.config_container)
        self.form_layout = QFormLayout(self.form_widget)
        self.form_layout.setContentsMargins(0, 0, 0, 0)
        self.form_layout.setSpacing(8)
        self.form_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.config_layout.addWidget(self.form_widget)

        self.limit_spin = ReadableSpinBox(self.form_widget)
        self.limit_spin.setRange(1, 999)
        self.limit_spin.setValue(1)
        self.form_layout.addRow(
            self._row_label(self.tr("Maximum runs per period")), self.limit_spin
        )

        self.source_combo = ElidedComboBox(self.form_widget)
        self.source_combo.addItem(self.tr("By period"), userData=SOURCE_PERIODIC)
        self.source_combo.addItem(
            self.tr("Cron expression (advanced)"), userData=SOURCE_CRON
        )
        self.form_layout.addRow(
            self._row_label(self.tr("Window based on")), self.source_combo
        )

        self.period_combo = ElidedComboBox(self.form_widget)
        self.period_combo.addItem(self.tr("Daily"), userData=PERIOD_DAILY)
        self.period_combo.addItem(self.tr("Weekly"), userData=PERIOD_WEEKLY)
        self.period_combo.addItem(self.tr("Monthly"), userData=PERIOD_MONTHLY)
        self.form_layout.addRow(self._row_label(self.tr("Period")), self.period_combo)

        self.time_picker = TimePicker(self.form_widget)
        self.time_picker.setTime(QTime(0, 0))
        self._configure_time_picker(self.time_picker)
        self.form_layout.addRow(
            self._row_label(self.tr("Start time")), self.time_picker
        )

        self.end_time_picker = TimePicker(self.form_widget)
        self.end_time_picker.setTime(QTime(0, 0))
        self._configure_time_picker(self.end_time_picker)
        self.form_layout.addRow(
            self._row_label(self.tr("End time")), self.end_time_picker
        )

        self.weekday_combo = ElidedComboBox(self.form_widget)
        weekdays = [
            (self.tr("Monday"), 1),
            (self.tr("Tuesday"), 2),
            (self.tr("Wednesday"), 3),
            (self.tr("Thursday"), 4),
            (self.tr("Friday"), 5),
            (self.tr("Saturday"), 6),
            (self.tr("Sunday"), 7),
        ]
        for label, value in weekdays:
            self.weekday_combo.addItem(label, userData=value)
        self.form_layout.addRow(
            self._row_label(self.tr("Weekday")), self.weekday_combo
        )

        self.day_spin = ReadableSpinBox(self.form_widget)
        self.day_spin.setRange(1, 31)
        self.day_spin.setValue(1)
        self.form_layout.addRow(
            self._row_label(self.tr("Day of month")), self.day_spin
        )

        self.cron_input = LineEdit(self.form_widget)
        self.cron_input.setText(DEFAULT_CRON_EXPRESSION)
        self.cron_input.setPlaceholderText(
            self.tr("minute hour day month weekday, e.g. 0 9 * * *")
        )
        self.cron_input.setClearButtonEnabled(True)
        self.form_layout.addRow(
            self._row_label(self.tr("Cron expression")), self.cron_input
        )

        self.cron_info_label = CaptionLabel(self.form_widget)
        self.cron_info_label.setWordWrap(True)
        self.form_layout.addRow(self.cron_info_label)

        self.within_combo = ElidedComboBox(self.form_widget)
        self.within_combo.addItem(self.tr("Allowed to run"), userData=WITHIN_ALLOW)
        self.within_combo.addItem(self.tr("Blocked from running"), userData=WITHIN_BLOCK)
        self.form_layout.addRow(
            self._row_label(self.tr("Within the window")), self.within_combo
        )

        notify_title = BodyLabel(self.tr("Notification"))
        notify_title.setStyleSheet("font-weight: 600;")
        self.config_layout.addWidget(notify_title)
        self.notify_form = QFormLayout()
        self.notify_form.setContentsMargins(0, 0, 0, 0)
        self.notify_form.setSpacing(8)
        self.config_layout.addLayout(self.notify_form)

        self.notify_switch = SwitchButton(self.config_container)
        self.notify_switch.setOnText(self.tr("Enabled"))
        self.notify_switch.setOffText(self.tr("Disabled"))
        self.notify_form.addRow(
            self._row_label(self.tr("System notification")), self.notify_switch
        )

        self.external_notify_switch = SwitchButton(self.config_container)
        self.external_notify_switch.setOnText(self.tr("Enabled"))
        self.external_notify_switch.setOffText(self.tr("Disabled"))
        self.notify_form.addRow(
            self._row_label(self.tr("External notification")),
            self.external_notify_switch,
        )

        self.notify_when_combo = ElidedComboBox(self.config_container)
        self.notify_when_combo.addItem(self.tr("When this run is skipped"), userData="skipped")
        self.notify_when_combo.addItem(self.tr("When this run is allowed"), userData="allowed")
        self.notify_form.addRow(
            self._row_label(self.tr("Notify when")), self.notify_when_combo
        )

        self.status_card = SimpleCardWidget(self.config_container)
        self.status_card.setClickEnabled(False)
        status_layout = QVBoxLayout(self.status_card)
        status_layout.setContentsMargins(12, 10, 12, 10)
        status_layout.setSpacing(4)
        status_title = CaptionLabel(self.tr("Current status"))
        status_layout.addWidget(status_title)
        self.status_label = BodyLabel("")
        self.status_label.setWordWrap(True)
        status_layout.addWidget(self.status_label)
        self.config_layout.addWidget(self.status_card)

    @staticmethod
    def _row_label(text: str) -> BodyLabel:
        """表单行标签：窄栏里允许换行，不把输入控件挤出可视区域。"""
        label = form_label(text)
        label.setWordWrap(True)
        return label

    @staticmethod
    def _configure_time_picker(picker: TimePicker) -> None:
        """收窄时间选择器两列；默认每列 120px，远超选项栏可用宽度。"""
        picker.setColumnWidth(0, TIME_PICKER_COLUMN_WIDTH)
        picker.setColumnWidth(1, TIME_PICKER_COLUMN_WIDTH)

    def _bind_signals(self) -> None:
        self.enable_switch.checkedChanged.connect(self._on_value_changed)
        self.rule_type_switch.currentItemChanged.connect(self._on_value_changed)
        self.limit_spin.valueChanged.connect(self._on_value_changed)
        self.source_combo.currentIndexChanged.connect(self._on_value_changed)
        self.period_combo.currentIndexChanged.connect(self._on_value_changed)
        self.time_picker.timeChanged.connect(self._on_value_changed)
        self.end_time_picker.timeChanged.connect(self._on_value_changed)
        self.weekday_combo.currentIndexChanged.connect(self._on_value_changed)
        self.day_spin.valueChanged.connect(self._on_value_changed)
        self.cron_input.textChanged.connect(self._on_value_changed)
        self.within_combo.currentIndexChanged.connect(self._on_value_changed)
        self.notify_switch.checkedChanged.connect(self._on_value_changed)
        self.external_notify_switch.checkedChanged.connect(self._on_value_changed)
        self.notify_when_combo.currentIndexChanged.connect(self._on_value_changed)

    # ------------------------------------------------------------------
    # Public API（沿用旧组件的调用方式）
    # ------------------------------------------------------------------

    def set_config(self, config: Optional[Dict[str, Any]], emit: bool = True) -> None:
        normalized = normalize_run_rule_config(config)
        self._updating = True
        self._config = normalized
        rule = normalized["rule"]
        notify = normalized["notify"]

        self.enable_switch.setChecked(bool(normalized["enabled"]))
        self.rule_type_switch.setCurrentItem(
            rule["type"] if rule["type"] in ("quota", "window") else "quota"
        )
        self._set_combo_value(self.source_combo, rule["source"], 0)
        self._set_combo_value(self.period_combo, rule["period"], 0)
        hour, minute = parse_at(rule["at"])
        self.time_picker.setTime(QTime(hour, minute))
        end_hour, end_minute = parse_at(rule["end_at"])
        self.end_time_picker.setTime(QTime(end_hour, end_minute))
        self._set_combo_value(self.weekday_combo, rule["weekday"], 0)
        self.day_spin.setValue(int(rule["day"]))
        self.limit_spin.setValue(int(rule["limit"]))
        self.cron_input.setText(str(rule["expression"]))
        self._set_combo_value(self.within_combo, rule["within"], 0)
        self.notify_switch.setChecked(bool(notify["system"]))
        self.external_notify_switch.setChecked(bool(notify["external"]))
        self._set_combo_value(self.notify_when_combo, notify["when"], 0)
        self._updating = False

        self._sync_visibility()
        self._refresh_preview()
        if emit:
            self.config_changed.emit(deepcopy(self._config))

    def get_config(self) -> Dict[str, Any]:
        return deepcopy(self._config)

    def set_runtime_state(
        self,
        state: Optional[Dict[str, Any]],
        speedrun_cfg: Optional[Dict[str, Any]] = None,
    ) -> None:
        self._state = normalize_state(state)
        self._refresh_preview()

    def refresh_preview(self) -> None:
        """供外部在状态变化/时间跨过边界后刷新摘要（测试也可直接调用）。"""
        self._refresh_preview()

    # ------------------------------------------------------------------
    # 状态处理
    # ------------------------------------------------------------------

    def _now(self) -> datetime:
        provider = self.now_provider
        if callable(provider):
            return provider()
        return datetime.now()

    def _on_value_changed(self, *args: Any, **kwargs: Any) -> None:  # type: ignore[override]
        if self._updating:
            return
        self._sync_visibility()
        self._emit_change()

    def _emit_change(self) -> None:
        self._config = self._collect_config()
        self._refresh_preview()
        self.config_changed.emit(deepcopy(self._config))

    def _collect_config(self) -> Dict[str, Any]:
        config = deepcopy(self._config)
        # 迁移提示只在首次展示时生效；用户任何一次编辑保存后清除。
        config.pop("migration_notice", None)
        config["schema"] = 2
        config["enabled"] = bool(self.enable_switch.isChecked())
        rule = dict(config.get("rule") or default_rule())
        rule["type"] = self._current_rule_type()
        rule["period"] = str(self._combo_value(self.period_combo, PERIOD_DAILY))
        rule["at"] = self._current_time_text()
        rule["end_at"] = self._current_end_time_text()
        rule["weekday"] = int(self._combo_value(self.weekday_combo, 1))
        rule["day"] = int(self.day_spin.value())
        rule["limit"] = int(self.limit_spin.value())
        rule["source"] = str(self._combo_value(self.source_combo, SOURCE_PERIODIC))
        rule["expression"] = (
            self.cron_input.text().strip() or DEFAULT_CRON_EXPRESSION
        )
        rule["within"] = str(self._combo_value(self.within_combo, WITHIN_ALLOW))
        config["rule"] = rule
        notify = dict(config.get("notify") or default_notify())
        notify["system"] = bool(self.notify_switch.isChecked())
        notify["external"] = bool(self.external_notify_switch.isChecked())
        notify["when"] = str(self._combo_value(self.notify_when_combo, "skipped"))
        config["notify"] = notify
        return normalize_run_rule_config(config)

    def _current_rule_type(self) -> str:
        route = str(self.rule_type_switch.currentRouteKey() or RULE_QUOTA)
        return route if route in (RULE_QUOTA, RULE_WINDOW) else RULE_QUOTA

    def _current_time_text(self) -> str:
        value = self.time_picker.getTime()
        return normalize_at(f"{value.hour():02d}:{value.minute():02d}")

    def _current_end_time_text(self) -> str:
        value = self.end_time_picker.getTime()
        return normalize_at(f"{value.hour():02d}:{value.minute():02d}")

    def _sync_visibility(self) -> None:
        enabled = bool(self.enable_switch.isChecked())
        self.config_container.setVisible(enabled)
        if not enabled:
            return
        rule_type = self._current_rule_type()
        source = str(self._combo_value(self.source_combo, SOURCE_PERIODIC))
        period = str(self._combo_value(self.period_combo, PERIOD_DAILY))
        is_window = rule_type == RULE_WINDOW
        periodic = (not is_window) or source == SOURCE_PERIODIC
        is_cron = is_window and source == SOURCE_CRON

        visibility = {
            self.limit_spin: not is_window,
            self.source_combo: is_window,
            self.period_combo: periodic,
            self.time_picker: periodic,
            self.end_time_picker: is_window and source == SOURCE_PERIODIC,
            self.weekday_combo: periodic and period == PERIOD_WEEKLY,
            self.day_spin: periodic and period == PERIOD_MONTHLY,
            self.cron_input: is_cron,
            self.cron_info_label: is_cron,
            self.within_combo: is_window,
        }
        for field, visible in visibility.items():
            self._set_form_row_visible(self.form_layout, field, visible)

    def _set_form_row_visible(
        self, layout: QFormLayout, field: QWidget, visible: bool
    ) -> None:
        field.setVisible(visible)
        label = layout.labelForField(field)
        if label is not None:
            label.setVisible(visible)

    # ------------------------------------------------------------------
    # 说明文案（摘要 / 当前状态 / Cron 预览）
    # ------------------------------------------------------------------

    def _refresh_preview(self) -> None:
        config = self._config
        if config.get("migration_notice"):
            self.notice_label.setText(
                self.tr(
                    "This rule came from an old configuration that could never run. It has been migrated to unrestricted (rule off). Please review and reconfigure it."
                )
            )
            self.notice_label.setVisible(True)
        else:
            self.notice_label.setVisible(False)
        enabled = bool(config.get("enabled"))
        self.config_container.setVisible(enabled)
        if not enabled:
            self.summary_label.setText(
                self.tr("Run rule is off: the task runs every time it is triggered.")
            )
            return

        self.summary_label.setText(self._summary_text(config))
        self._refresh_cron_info(config)
        decision = evaluate_run_rule(config, self._state, self._now())
        self.status_label.setText(self._status_text(config, decision))

    def _summary_text(self, config: Dict[str, Any]) -> str:
        rule = config["rule"]
        if rule["type"] == RULE_QUOTA:
            text = self.tr(
                "A new period starts {}. Maximum runs per period: {}."
            ).format(self._cycle_text(rule), rule["limit"])
        elif rule["source"] == SOURCE_CRON:
            if rule["within"] == WITHIN_ALLOW:
                text = self.tr(
                    "From today's Cron trigger time until the end of the day: allowed to run. Re-evaluated at 00:00."
                )
            else:
                text = self.tr(
                    "From today's Cron trigger time until the end of the day: not allowed to run. Re-evaluated at 00:00."
                )
        else:
            duration = window_duration_minutes(rule["at"], rule["end_at"])
            if rule["period"] == PERIOD_DAILY and duration == 24 * 60:
                text = (
                    self.tr("Allowed to run all day.")
                    if rule["within"] == WITHIN_ALLOW
                    else self.tr("Blocked from running all day.")
                )
            else:
                range_text = self._window_range_text(rule)
                if rule["within"] == WITHIN_ALLOW:
                    text = self.tr(
                        "Allowed to run: {}. Skipped at other times."
                    ).format(range_text)
                else:
                    text = self.tr(
                        "Blocked from running: {}. Allowed at other times."
                    ).format(range_text)

        if (
            rule["type"] == RULE_QUOTA or rule["source"] == SOURCE_PERIODIC
        ) and rule["period"] == PERIOD_MONTHLY and int(rule["day"]) > 28:
            text += "\n" + self.tr(
                "If the month has no day {}, the period starts on its last day."
            ).format(rule["day"])
        return text

    def _cycle_text(self, rule: Dict[str, Any]) -> str:
        at = rule["at"]
        if rule["period"] == PERIOD_DAILY:
            return self.tr("every day at {}").format(at)
        if rule["period"] == PERIOD_WEEKLY:
            return self.tr("every {} at {}").format(
                self._combo_text_for_data(self.weekday_combo, rule["weekday"]), at
            )
        return self.tr("every month on day {} at {}").format(rule["day"], at)

    def _window_range_text(self, rule: Dict[str, Any]) -> str:
        base = self._cycle_text(rule)
        at = rule["at"]
        end = rule["end_at"]
        if window_duration_minutes(at, end) == 24 * 60:
            return self.tr("{} for 24 hours").format(base)
        if end <= at:
            return self.tr("{} to {} the next day").format(base, end)
        return self.tr("{} to {}").format(base, end)

    def _refresh_cron_info(self, config: Dict[str, Any]) -> None:
        rule = config["rule"]
        is_cron = rule["type"] == RULE_WINDOW and rule["source"] == SOURCE_CRON
        if not is_cron:
            self.cron_info_label.setVisible(False)
            return
        expression = rule["expression"]
        problem = cron_problem(expression)
        if problem == "invalid_cron":
            self._set_cron_info(
                self.tr(
                    "Invalid Cron expression. The rule is inactive and the task will run without restriction."
                ),
                error=True,
            )
            return
        if problem == "croniter_missing":
            self._set_cron_info(
                self.tr(
                    "croniter is not installed, so the Cron rule cannot be evaluated; the task will run without restriction."
                ),
                error=True,
            )
            return

        now = self._now()
        first = first_cron_fire_of_day(expression, now)
        upcoming = next_cron_fire(expression, now)
        first_text = first.strftime("%H:%M") if first is not None else self.tr("none")
        next_text = (
            upcoming.strftime("%Y-%m-%d %H:%M") if upcoming is not None else "—"
        )
        self._set_cron_info(
            self.tr("Today's trigger: {}. Next trigger: {}.").format(
                first_text, next_text
            ),
            error=False,
        )

    def _set_cron_info(self, text: str, error: bool) -> None:
        self.cron_info_label.setText(text)
        self.cron_info_label.setStyleSheet("color: #d13438;" if error else "")

    def _status_text(
        self, config: Dict[str, Any], decision: RunRuleDecision
    ) -> str:
        rule = config["rule"]
        code = decision.code
        if code == CODE_INVALID_RULE:
            if decision.error == "invalid_cron":
                return self.tr(
                    "Invalid Cron expression. The rule is inactive and the task will run without restriction."
                )
            return self.tr(
                "croniter is not installed, so the Cron rule cannot be evaluated; the task will run without restriction."
            )

        if rule["type"] == RULE_QUOTA:
            start = self._format_dt(decision.period_start)
            end = self._format_dt(decision.period_end)
            next_reset = self._format_dt(decision.next_change)
            if code == CODE_QUOTA_AVAILABLE:
                return self.tr(
                    "Current period: {} – {}. Used {} of {} runs; this run is allowed. Next reset: {}."
                ).format(start, end, decision.used, decision.limit, next_reset)
            return self.tr(
                "Current period: {} – {}. Used {} of {} runs, limit reached; this run will be skipped. Next reset: {}."
            ).format(start, end, decision.used, decision.limit, next_reset)

        if rule["source"] == SOURCE_CRON:
            next_fire = self._format_dt(decision.next_fire)
            if decision.in_window:
                if decision.allow:
                    return self.tr(
                        "Today's Cron trigger time has arrived; this run is allowed. Re-evaluated at 00:00."
                    )
                return self.tr(
                    "Today's Cron trigger time has arrived; this run will be skipped. Re-evaluated at 00:00."
                )
            if decision.allow:
                return self.tr(
                    "Today's Cron trigger time has not arrived; this run is allowed. Next trigger: {}."
                ).format(next_fire)
            return self.tr(
                "Today's Cron trigger time has not arrived; this run will be skipped. Next trigger: {}."
            ).format(next_fire)

        start = self._format_dt(decision.window_start)
        end = self._format_dt(decision.window_end)
        next_start = self._format_dt(decision.period_end)
        duration = window_duration_minutes(rule["at"], rule["end_at"])
        if rule["period"] == PERIOD_DAILY and duration == 24 * 60:
            if decision.allow:
                return self.tr("Allowed to run all day; this run is allowed.")
            return self.tr(
                "Blocked from running all day; this run will be skipped."
            )
        if rule["within"] == WITHIN_ALLOW:
            if decision.allow:
                return self.tr(
                    "Allowed window: {} – {}. This run is allowed; window ends: {}."
                ).format(start, end, end)
            return self.tr(
                "Allowed window: {} – {}. This run will be skipped; next window starts: {}."
            ).format(start, end, next_start)
        if decision.allow:
            return self.tr(
                "Blocked window: {} – {}. This run is allowed; next blocked window starts: {}."
            ).format(start, end, next_start)
        return self.tr(
            "Blocked window: {} – {}. This run will be skipped; allowed again at: {}."
        ).format(start, end, end)

    @staticmethod
    def _format_dt(value: Optional[datetime]) -> str:
        return value.strftime("%Y-%m-%d %H:%M") if value is not None else "—"

    # ------------------------------------------------------------------
    # 控件读取辅助
    # ------------------------------------------------------------------

    @staticmethod
    def _set_combo_value(combo: ComboBox, value: Any, fallback_index: int = 0) -> None:
        for idx in range(combo.count()):
            if combo.itemData(idx) == value:
                combo.setCurrentIndex(idx)
                return
        if combo.count():
            combo.setCurrentIndex(fallback_index)

    @staticmethod
    def _combo_value(combo: ComboBox, default: Any = None) -> Any:
        idx = combo.currentIndex()
        if idx < 0:
            return default
        data = combo.itemData(idx)
        return data if data is not None else default

    @staticmethod
    def _combo_text_for_data(combo: ComboBox, value: Any) -> str:
        idx = combo.findData(value)
        if idx < 0:
            return str(value)
        return combo.itemText(idx)


__all__ = ["RunRuleConfigWidget"]
