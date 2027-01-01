"""Exercise the editor and desktop command owner without touching the user's scheduler."""

# ruff: noqa: DTZ001, DTZ005 - the editor uses local calendar fields

import asyncio
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PySide6.QtCore import QDateTime, QEvent
from PySide6.QtWidgets import QApplication, QPushButton
from qfluentwidgets import CheckBox, TransparentToolButton

from app.desktop.facade.schedule_facade import ScheduleFacade
from app.desktop.schedule_service import ScheduleEntry, ScheduleService
from app.desktop.signals import ViewSignalBus
from app.desktop.system_scheduler.windows import (
    WindowsTaskSchedulerBackend,
    build_task_xml,
)
from app.presentation.schedule import ScheduleDraft
from app.view.schedule_interface import ScheduleInterface


def entry(**overrides):
    attrs = {
        "entry_id": "key",
        "config_id": "A",
        "name": "Alpha",
        "enabled": True,
        "schedule_type": "daily",
        "params": {"hour": 9, "minute": 30},
        "created_at": datetime.now(),
        "force_start": False,
    }
    return ScheduleEntry(**(attrs | overrides))


@pytest.fixture
def schedules():
    app = QApplication.instance() or QApplication([])
    backend = Mock(is_supported=True, supports_disabled=True)
    backend.install.return_value = backend.set_enabled.return_value = (
        backend.remove.return_value
    ) = True
    backend.list_all_entries.return_value = []
    with patch(
        "app.desktop.schedule_service.get_system_scheduler_backend",
        return_value=backend,
    ):
        service = ScheduleService()
    snapshot = [{"item_id": "A", "name": "Alpha"}, {"item_id": "B", "name": "Beta"}]
    services = SimpleNamespace(
        schedules=ScheduleFacade(service),
        configs=SimpleNamespace(list_configs=lambda: list(snapshot)),
        view_signals=ViewSignalBus(),
    )
    notices = []
    service.notification_requested.connect(lambda level, msg: notices.append(level))
    service.schedules_changed.connect(services.view_signals.schedules_changed)
    yield services, backend, service, notices, snapshot
    app.processEvents()


def dispose(page):
    page.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize(
    "kind, expected",
    [
        ("single", {"run_at": "2032-01-06T09:30:00"}),
        ("daily", {"interval_days": 3}),
        ("weekly", {"weekdays": [0, 4], "interval_weeks": 3}),
        ("monthly", {"month": 3, "month_day": 10}),
    ],
)
def test_trigger_draft_only_uses_visible_controls(kind, expected):
    start = datetime(2032, 1, 6, 9, 30)
    draft = ScheduleDraft(
        "B",
        kind,
        start,
        interval=3,
        weekdays=(0, 4),
        month=3,
        day=10,
        force_start=True,
        reuse_existing=True,
        run_elevated=True,
    )
    task = draft.entry("Beta", datetime(2032, 1, 1))
    if kind != "single":
        expected |= {"hour": 9, "minute": 30, "start_at": start.isoformat()}
    assert task.params == expected
    assert task.force_start and task.reuse_existing and task.run_elevated
    assert task.name == "Beta" and task.config_id == "B"


def test_monthly_by_weekday_never_runs_on_start_day_by_accident():
    now = datetime(2032, 1, 1)
    start = datetime(2032, 1, 2, 10, 15)
    task = ScheduleDraft(
        "B", "monthly", start, use_ordinal=True, ordinal=4, weekday=2
    ).entry("Beta", now)
    assert "month_day" not in task.params
    assert task.compute_next_run(now) == datetime(2032, 1, 28, 10, 15)


@pytest.mark.parametrize(
    "kind, params",
    [
        ("single", {}),
        ("weekly", {}),
        ("monthly", {"month": 2, "day": 30}),
        ("monthly", {"month": None}),
        ("monthly", {"day": None}),
        ("monthly", {"use_ordinal": True, "weekday": None}),
        ("monthly", {"use_ordinal": True, "ordinal": None}),
    ],
)
def test_invalid_drafts_are_rejected_before_system_call(kind, params):
    now = datetime(2032, 1, 1)
    with pytest.raises(ValueError):
        ScheduleDraft("A", kind, now, **params).entry("Alpha", now)


def test_add_failure_preserves_draft_and_config_selection(schedules):
    services, backend, service, notices, configs = schedules
    page = ScheduleInterface(services)
    form = page.form

    async def run():
        await services.schedules.ensure_loaded()
        form.config_selector.setCurrentIndex(1)
        form.trigger_group.button(1).click()
        form.daily_interval_spin.setValue(4)
        form.force_checkbox.setChecked(True)
        configs.reverse()
        configs[0]["name"] = "Beta 2"
        services.view_signals.config_changed.emit("A")
        assert form.config_selector.currentData() == "B"
        backend.install.return_value = False
        form.add_button.click()
        form.add_button.click()
        assert not form.add_button.isEnabled()
        await service.wait_idle()
        backend.install.assert_called_once()
        assert notices == ["warning"]
        assert not services.schedules.get_schedules()
        assert form.daily_interval_spin.value() == 4
        assert form.add_button.isEnabled()
        backend.install.return_value = True
        form.add_button.click()
        await service.wait_idle()
        (task,) = services.schedules.get_schedules()
        assert task.config_id == "B" and task.name == "Beta 2"
        assert task.force_start and task.params["interval_days"] == 4
        assert notices == ["warning", "info"]
        del configs[0]
        form.add_button.click()
        services.view_signals.config_changed.emit("A")
        assert form.config_selector.currentData() is None
        form.add_button.click()
        await service.wait_idle()
        assert backend.install.call_count == 2

    try:
        asyncio.run(run())
    finally:
        dispose(page)


def test_long_configuration_keeps_selection_and_actions_visible(schedules):
    services, backend, _, _, configs = schedules
    name = "Long description and a distinct configuration suffix " * 8
    configs[0]["name"] = name
    backend.list_all_entries.return_value = [entry()]
    page = ScheduleInterface(services)
    selector = page.form.config_selector
    table = page.listing.schedule_table

    async def run():
        await services.schedules.ensure_loaded()
        page.resize(1098, 735)
        page.show()
        QApplication.processEvents()
        assert selector.currentData() == "A"
        assert selector.currentText() == name == selector.toolTip()
        assert "…" in QPushButton.text(selector)
        cell = table.item(0, 0)
        assert cell is not None
        assert cell.text() == name == cell.toolTip()
        assert table.columnWidth(2) >= table.columnWidth(0) - 1
        assert table.horizontalScrollBar().maximum() == 0
        action = table.cellWidget(0, 8)
        assert (
            action.isVisible() and action.geometry().right() < table.viewport().width()
        )
        selector.setCurrentIndex(1)
        assert selector.currentData() == "B" and not selector.toolTip()

    try:
        asyncio.run(run())
    finally:
        dispose(page)


def test_toggle_and_remove_are_confirmed_by_system_and_local_time_is_shown(schedules):
    services, backend, service, notices, _ = schedules
    next_run = datetime(2035, 4, 1, 22, 45, tzinfo=timezone(-timedelta(hours=7)))
    backend.list_all_entries.return_value = [entry(next_run=next_run)]
    page = ScheduleInterface(services)
    table = page.listing.schedule_table

    def enabled():
        checkbox = table.cellWidget(0, 7).findChild(CheckBox)
        assert checkbox is not None
        return checkbox

    def remove():
        button = table.cellWidget(0, 8).findChild(TransparentToolButton)
        assert button is not None
        return button

    async def run():
        await services.schedules.ensure_loaded()
        cell = table.item(0, 3)
        assert cell is not None
        assert cell.text() == next_run.astimezone().strftime(
            "%Y-%m-%d %H:%M"
        )
        backend.set_enabled.return_value = False
        enabled().click()
        await service.wait_idle()
        assert enabled().isChecked()
        backend.set_enabled.return_value = True
        enabled().click()
        await service.wait_idle()
        assert not enabled().isChecked()
        assert not services.schedules.get_schedules()[0].enabled
        backend.set_enabled.side_effect = OSError("refused")
        enabled().click()
        await service.wait_idle()
        assert not enabled().isChecked()
        backend.set_enabled.side_effect = None
        enabled().click()
        await service.wait_idle()
        assert enabled().isChecked()
        assert backend.set_enabled.call_count == 4
        backend.remove.return_value = False
        remove().click()
        await service.wait_idle()
        assert table.rowCount() == 1
        backend.remove.return_value = True
        remove().click()
        await service.wait_idle()
        assert table.rowCount() == 0
        assert notices == ["warning", "info", "warning", "info", "warning", "info"]

    try:
        asyncio.run(run())
    finally:
        dispose(page)


def test_load_retry_and_no_disabled_entries_on_crontab(schedules):
    services, backend, service, notices, _ = schedules
    backend.supports_disabled = False
    backend.list_all_entries.side_effect = [OSError("offline"), []]
    page = ScheduleInterface(services)

    async def run():
        assert not await services.schedules.ensure_loaded()
        assert not page.form.add_button.isEnabled()
        page.retry.click()
        await service.wait_idle()
        assert page.form.add_button.isEnabled()
        assert page.form.enabled_checkbox.isHidden()
        assert page.listing.schedule_table.isColumnHidden(7)
        page.form.single_datetime.setDateTime(QDateTime.currentDateTime().addDays(1))
        page.form.add_button.click()
        await service.wait_idle()
        assert backend.install.call_args.args[0].enabled
        assert notices == ["warning", "info"]

    try:
        asyncio.run(run())
    finally:
        dispose(page)


def test_detach_during_install_drains_one_desktop_command(schedules):
    services, backend, service, _, _ = schedules
    finished = threading.Event()
    attempts = []

    def install(*args):
        attempts.append(threading.get_ident())
        return finished.wait(2)

    backend.install.side_effect = install

    async def run():
        await services.schedules.ensure_loaded()
        page = ScheduleInterface(services)
        page.form.trigger_group.button(1).click()
        page.form.add_button.click()
        dispose(page)
        replacement = ScheduleInterface(services)
        try:
            assert not replacement.form.add_button.isEnabled()
            service.begin_shutdown()
            assert not services.schedules.add_schedule(entry())
            waiter = asyncio.create_task(service.wait_idle())
            await asyncio.sleep(0)
            assert not waiter.done()
            finished.set()
            await waiter
            assert len(attempts) == 1 and attempts[0] != threading.get_ident()
            assert replacement.listing.schedule_table.rowCount() == 1
        finally:
            finished.set()
            dispose(replacement)

    asyncio.run(run())


def test_disabled_windows_entry_survives_xml_round_trip():
    task = entry(enabled=False)
    with patch(
        "app.desktop.system_scheduler.windows.resolve_schedule_launch_command",
        return_value=("MFW.exe", "--config-id=A --direct-run"),
    ):
        xml = build_task_xml(task)
    assert "<Enabled>false</Enabled>" in xml
    parsed = WindowsTaskSchedulerBackend()._parse_task_xml("key", xml)
    assert parsed and not parsed.enabled


@pytest.mark.parametrize("month", [0, 8])
@pytest.mark.parametrize("params", [{"month_day": 15}, {"ordinal": 4, "weekday": 3}])
def test_month_selector_survives_windows_xml_round_trip(month, params):
    task = entry(schedule_type="monthly", params=params | {"month": month})
    with patch(
        "app.desktop.system_scheduler.windows.resolve_schedule_launch_command",
        return_value=("MFW.exe", "--config-id=A --direct-run"),
    ):
        xml = build_task_xml(task)
    parsed = WindowsTaskSchedulerBackend()._parse_task_xml("key", xml)
    assert parsed and parsed.params["month"] == month
    assert all(parsed.params[key] == value for key, value in params.items())


@pytest.mark.parametrize("action", ["install", "remove"])
def test_unreadable_crontab_never_acts_as_an_empty_original(action):
    from app.desktop.system_scheduler.crontab import CrontabSchedulerBackend

    backend = CrontabSchedulerBackend()
    result = SimpleNamespace(
        returncode=1, stdout="", stderr="cannot open crontab: permission denied"
    )
    with (
        patch(
            "app.desktop.system_scheduler.unix_common.subprocess.run",
            return_value=result,
        ),
        patch("app.desktop.system_scheduler.crontab.write_user_crontab") as write,
        patch(
            "app.desktop.system_scheduler.crontab.build_managed_lines", return_value=[]
        ),
        pytest.raises(OSError),
    ):
        if action == "install":
            backend.install(entry())
        else:
            backend.remove("key")
    write.assert_not_called()


def test_empty_crontab_is_distinct_from_a_failed_read():
    from app.desktop.system_scheduler.unix_common import read_user_crontab

    result = SimpleNamespace(returncode=1, stdout="", stderr="no crontab for example")
    with patch(
        "app.desktop.system_scheduler.unix_common.subprocess.run", return_value=result
    ):
        assert read_user_crontab() == ""


def test_leap_day_and_distant_interval():
    start = datetime(2096, 3, 1, 6, 30)
    february = ScheduleDraft("A", "monthly", start, month=2, day=29)
    assert february.entry("Alpha", start).compute_next_run(start) == datetime(
        2104, 2, 29, 6, 30
    )
    weekly = ScheduleDraft("A", "weekly", start, weekdays=(0,), interval=2)
    now = start + timedelta(weeks=800)
    result = weekly.entry("Alpha", start).compute_next_run(now)
    assert result is not None
    assert result.weekday() == 0 and now < result <= now + timedelta(weeks=2)


def test_only_a_confirmed_local_registration_highlights_its_row(schedules):
    from app.widget.motion import preferences

    services, backend, service, _, _ = schedules
    page = ScheduleInterface(services)
    table = page.listing.schedule_table
    form = page.form

    async def run():
        await services.schedules.ensure_loaded()
        page.resize(1170, 760)
        page.show()
        QApplication.processEvents()
        emphasis = form.detail_container.emphasis
        for i in range(20):
            form.trigger_group.button(i % 4).click()
            assert [p.isVisible() for p in form._detail_pages] == [
                index == i % 4 for index in range(4)
            ]
        form.trigger_group.button(1).click()
        if not preferences().reduced:
            assert emphasis.value == 1
        backend.install.return_value = False
        form.add_button.click()
        assert page.listing.pending_id and table.added_row == -1
        await service.wait_idle()
        assert not page.listing.pending_id
        assert table.rowCount() == 0 and table.arrival.value == 0

        backend.install.return_value = True
        form.add_button.click()
        submitted = page.listing.pending_id
        await service.wait_idle()
        assert submitted == services.schedules.get_schedules()[0].entry_id
        assert table.added_row == 0 and not page.listing.pending_id
        if not preferences().reduced:
            assert table.arrival.value == 1
        table.grab()
        services.view_signals.schedules_changed.emit(services.schedules.get_schedules())
        assert table.added_row == -1 and table.arrival.value == 0
        assert backend.install.call_count == 2

        preferences().set_static(True)
        form.trigger_group.button(3).click()
        assert emphasis.value == 0 and form._detail_pages[3].isVisible()

    try:
        asyncio.run(run())
    finally:
        preferences().set_static(False)
        dispose(page)
