from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QTime, QTranslator, Qt
from PySide6.QtWidgets import (
    QApplication,
    QFormLayout,
    QPushButton,
    QScrollArea,
)

from app.core.run_rule import (
    append_success,
    default_run_rule_config,
    default_state,
    evaluate_run_rule,
    normalize_run_rule_config,
)
from app.view.task_interface.components.option_framework.run_rule_config_widget import (
    RunRuleConfigWidget,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def make_config(**rule_overrides):
    config = default_run_rule_config()
    config["enabled"] = True
    config["rule"].update(rule_overrides)
    return normalize_run_rule_config(config)


def state_with(*timestamps: datetime):
    state = default_state()
    for timestamp in timestamps:
        state = append_success(state, timestamp)
    return state


@pytest.fixture
def widget(qapp):
    instance = RunRuleConfigWidget(now_provider=lambda: datetime(2026, 12, 21, 6, 0))
    yield instance
    instance.deleteLater()


def test_default_is_off_and_editing_does_not_silently_enable(widget):
    assert widget.enable_switch.isChecked() is False
    assert widget.config_container.isHidden() is True
    assert "Run rule is off" in widget.summary_label.text()

    emitted = []
    widget.config_changed.connect(emitted.append)
    widget.limit_spin.setValue(3)
    assert emitted
    assert emitted[-1]["enabled"] is False
    assert emitted[-1]["rule"]["limit"] == 3

    widget.enable_switch.setChecked(True)
    assert emitted[-1]["enabled"] is True
    assert emitted[-1]["rule"]["limit"] == 3
    assert widget.config_container.isHidden() is False
    assert "Maximum runs per period: 3" in widget.summary_label.text()

    widget.enable_switch.setChecked(False)
    assert emitted[-1]["enabled"] is False
    assert widget.config_container.isHidden() is True


def test_first_enable_uses_safe_default_rule(widget):
    emitted = []
    widget.config_changed.connect(emitted.append)
    widget.enable_switch.setChecked(True)
    config = emitted[-1]
    assert config["schema"] == 2
    assert config["enabled"] is True
    assert config["rule"]["type"] == "quota"
    assert config["rule"]["period"] == "daily"
    assert config["rule"]["at"] == "00:00"
    assert config["rule"]["limit"] == 1


def test_quota_summary_and_status_use_same_evaluator(widget):
    config = make_config(type="quota", period="daily", at="05:00", limit=1)
    widget.set_config(config, emit=False)
    widget.set_runtime_state(state_with(datetime(2026, 12, 21, 5, 30)))
    assert "every day at 05:00" in widget.summary_label.text()
    assert "Maximum runs per period: 1" in widget.summary_label.text()
    assert "Used 1 of 1 runs, limit reached" in widget.status_label.text()
    assert "2026-12-22 05:00" in widget.status_label.text()

    widget.set_runtime_state(default_state())
    assert "Used 0 of 1 runs; this run is allowed" in widget.status_label.text()
    assert "2026-12-21 05:00" in widget.status_label.text()


def test_visibility_follows_rule_type_source_and_period(widget):
    widget.set_config(make_config(type="quota", period="daily"), emit=False)
    assert widget.limit_spin.isHidden() is False
    assert widget.period_combo.isHidden() is False
    assert widget.time_picker.isHidden() is False
    assert widget.end_time_picker.isHidden() is True
    assert widget.weekday_combo.isHidden() is True
    assert widget.day_spin.isHidden() is True
    assert widget.source_combo.isHidden() is True
    assert widget.within_combo.isHidden() is True
    assert widget.cron_input.isHidden() is True
    assert widget.cron_info_label.isHidden() is True

    widget._set_combo_value(widget.period_combo, "weekly", 0)
    assert widget.weekday_combo.isHidden() is False
    assert widget.day_spin.isHidden() is True
    widget._set_combo_value(widget.period_combo, "monthly", 0)
    assert widget.weekday_combo.isHidden() is True
    assert widget.day_spin.isHidden() is False

    widget.set_config(make_config(type="quota", period="daily"), emit=False)
    widget.rule_type_switch.setCurrentItem("window")
    assert widget.limit_spin.isHidden() is True
    assert widget.source_combo.isHidden() is False
    assert widget.within_combo.isHidden() is False
    assert widget.period_combo.isHidden() is False
    assert widget.time_picker.isHidden() is False
    assert widget.end_time_picker.isHidden() is False
    assert widget.cron_input.isHidden() is True

    widget._set_combo_value(widget.source_combo, "cron", 0)
    assert widget.period_combo.isHidden() is True
    assert widget.time_picker.isHidden() is True
    assert widget.end_time_picker.isHidden() is True
    assert widget.cron_input.isHidden() is False
    assert widget.cron_info_label.isHidden() is False
    assert widget.within_combo.isHidden() is False


def test_window_summary_status_for_cross_midnight_window(widget):
    config = make_config(
        type="window",
        source="periodic",
        within="allow",
        period="daily",
        at="22:00",
        end_at="06:00",
    )
    widget.set_config(config, emit=False)
    widget.now_provider = lambda: datetime(2026, 12, 21, 23, 0)
    widget.refresh_preview()
    assert "every day at 22:00 to 06:00 the next day" in widget.summary_label.text()
    assert "Allowed window: 2026-12-21 22:00" in widget.status_label.text()
    assert "window ends: 2026-12-22 06:00" in widget.status_label.text()

    widget.now_provider = lambda: datetime(2026, 12, 21, 12, 0)
    widget.refresh_preview()
    assert "This run will be skipped; next window starts: 2026-12-21 22:00" in widget.status_label.text()

    block = make_config(
        type="window",
        source="periodic",
        within="block",
        period="daily",
        at="22:00",
        end_at="06:00",
    )
    widget.set_config(block, emit=False)
    widget.now_provider = lambda: datetime(2026, 12, 21, 23, 0)
    widget.refresh_preview()
    assert "Blocked from running" in widget.summary_label.text()
    assert "This run will be skipped; allowed again at: 2026-12-22 06:00" in widget.status_label.text()

    widget.now_provider = lambda: datetime(2026, 12, 21, 12, 0)
    widget.refresh_preview()
    assert "This run is allowed; next blocked window starts: 2026-12-21 22:00" in widget.status_label.text()


def test_daily_full_day_window_is_described_as_all_day(widget):
    allow = make_config(
        type="window", source="periodic", within="allow", period="daily", at="05:00", end_at="05:00"
    )
    widget.set_config(allow, emit=False)
    assert widget.summary_label.text() == "Allowed to run all day."
    assert widget.status_label.text() == "Allowed to run all day; this run is allowed."

    block = make_config(
        type="window", source="periodic", within="block", period="daily", at="05:00", end_at="05:00"
    )
    widget.set_config(block, emit=False)
    assert widget.summary_label.text() == "Blocked from running all day."
    assert widget.status_label.text() == "Blocked from running all day; this run will be skipped."


def test_cron_summary_status_and_info(widget):
    widget.now_provider = lambda: datetime(2026, 12, 21, 4, 0)
    config = make_config(
        type="window", source="cron", within="allow", expression="0 5 * * *"
    )
    widget.set_config(config, emit=False)
    assert "From today's Cron trigger time until the end of the day: allowed to run" in widget.summary_label.text()
    assert "has not arrived; this run will be skipped. Next trigger: 2026-12-21 05:00" in widget.status_label.text()
    assert "Today's trigger: 05:00" in widget.cron_info_label.text()

    widget.now_provider = lambda: datetime(2026, 12, 21, 6, 0)
    widget.refresh_preview()
    assert "has arrived; this run is allowed" in widget.status_label.text()
    assert "2026-12-22 05:00" in widget.cron_info_label.text()


def test_invalid_cron_is_reported_and_rule_falls_back_to_allow(widget):
    config = make_config(
        type="window", source="cron", within="block", expression="not a cron"
    )
    widget.set_config(config, emit=False)
    assert "Invalid Cron expression" in widget.cron_info_label.text()
    assert "Invalid Cron expression" in widget.status_label.text()
    assert widget.get_config()["rule"]["expression"] == "not a cron"
    assert evaluate_run_rule(widget.get_config(), default_state(), datetime(2026, 12, 21, 6, 0)).allow is True


def test_collect_reads_window_and_notify_fields(widget):
    widget.set_config(
        make_config(
            type="window",
            source="periodic",
            within="block",
            period="weekly",
            weekday=2,
            at="22:00",
            end_at="06:00",
        ),
        emit=False,
    )
    emitted = []
    widget.config_changed.connect(emitted.append)
    widget.end_time_picker.setTime(QTime(7, 30))
    widget.end_time_picker.timeChanged.emit(QTime(7, 30))
    assert emitted
    assert emitted[-1]["rule"]["end_at"] == "07:30"
    assert emitted[-1]["rule"]["weekday"] == 2
    assert emitted[-1]["rule"]["type"] == "window"
    assert emitted[-1]["rule"]["within"] == "block"

    widget.notify_switch.setChecked(True)
    widget.external_notify_switch.setChecked(True)
    widget._set_combo_value(widget.notify_when_combo, "allowed", 0)
    assert emitted[-1]["notify"] == {
        "system": True,
        "external": True,
        "when": "allowed",
    }

    widget.rule_type_switch.setCurrentItem("quota")
    assert emitted[-1]["rule"]["type"] == "quota"
    assert emitted[-1]["rule"]["limit"] == 1


def test_set_config_none_returns_to_disabled_default(widget):
    widget.set_config(
        make_config(type="window", source="cron", within="block", expression="0 5 * * *"),
        emit=False,
    )
    assert widget.get_config()["enabled"] is True
    widget.set_config(None, emit=False)
    config = widget.get_config()
    assert config == default_run_rule_config()
    assert "Run rule is off" in widget.summary_label.text()
    assert widget.config_container.isHidden() is True


def test_migration_notice_is_shown_and_cleared_by_the_next_edit(widget):
    dead = normalize_run_rule_config(
        {
            "enabled": True,
            "condition": {"type": "run_count", "count": 1, "refresh_hour": 5},
            "action": {"type": "skip"},
        }
    )
    widget.set_config(dead, emit=False)
    assert widget.notice_label.isHidden() is False
    assert "old configuration that could never run" in widget.notice_label.text()
    assert widget.enable_switch.isChecked() is False

    emitted = []
    widget.config_changed.connect(emitted.append)
    widget.limit_spin.setValue(2)
    assert "migration_notice" not in emitted[-1]
    assert widget.notice_label.isHidden() is True


def test_narrow_layout_wraps_labels_and_compacts_time_pickers(widget):
    for picker in (widget.time_picker, widget.end_time_picker):
        visible_columns = [c for c in picker.columns if not c.isHidden()]
        assert len(visible_columns) == 2
        assert sum(column.maximumWidth() for column in visible_columns) < 200
    for layout in (widget.form_layout, widget.notify_form):
        for row in range(layout.rowCount()):
            label_item = layout.itemAt(row, QFormLayout.ItemRole.LabelRole)
            if label_item is not None and label_item.widget() is not None:
                assert label_item.widget().wordWrap() is True


def test_rule_number_spin_keeps_enough_text_area(widget, qapp):
    widget.set_config(make_config(period="monthly", day=23, limit=5), emit=False)
    widget.resize(311, 700)
    widget.show()
    qapp.processEvents()
    try:
        for spin, expected in ((widget.limit_spin, "5"), (widget.day_spin, "23")):
            assert spin.value() == int(expected)
            assert spin.lineEdit().text() == expected
            assert spin.lineEdit().width() > 50
            margins = spin.lineEdit().textMargins()
            assert margins.left() > 0
            assert margins.right() >= 80
    finally:
        widget.close()


def test_run_rule_page_fits_narrow_option_card(qapp):
    translator = QTranslator(qapp)
    qm_path = (
        Path(__file__).resolve().parent.parent / "app" / "i18n" / "i18n.zh_CN.qm"
    )
    assert translator.load(str(qm_path))
    qapp.installTranslator(translator)
    scroll = QScrollArea()
    try:
        page = RunRuleConfigWidget(now_provider=lambda: datetime(2026, 12, 21, 6, 0))
        page.set_config(make_config(), emit=False)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        scroll.setWidget(page)
        scroll.resize(331, 700)
        scroll.show()
        qapp.processEvents()

        assert page.minimumSizeHint().width() <= scroll.viewport().width()
        assert page.width() <= scroll.viewport().width()
        for field in (
            page.limit_spin,
            page.period_combo,
            page.time_picker,
            page.notify_when_combo,
        ):
            assert field.mapTo(page, field.rect().topRight()).x() < page.width()
    finally:
        scroll.close()
        scroll.deleteLater()
        qapp.removeTranslator(translator)
        qapp.processEvents()


def test_long_combo_text_is_elided_instead_of_clipped(widget, qapp):
    widget.set_config(make_config(), emit=False)
    widget.show()
    qapp.processEvents()
    combo = widget.notify_when_combo
    full_text = combo.currentText()

    combo.setFixedWidth(100)
    qapp.processEvents()
    assert combo.text() == full_text
    assert combo.currentText() == full_text
    assert QPushButton.text(combo) != full_text
    assert "…" in QPushButton.text(combo)

    combo.setFixedWidth(1000)
    qapp.processEvents()
    assert QPushButton.text(combo) == full_text
    combo.setMinimumWidth(0)
    combo.setMaximumWidth(16777215)
    widget.close()
