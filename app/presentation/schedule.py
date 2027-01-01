"""Validate local calendar input. OS registration and recurrence live in Desktop."""

import calendar
from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QObject, Signal, Slot

from app.desktop.facade.schedule_facade import (
    SCHEDULE_DAILY,
    SCHEDULE_MONTHLY,
    SCHEDULE_SINGLE,
    SCHEDULE_WEEKLY,
    ScheduleEntry,
)


@dataclass(frozen=True, slots=True)
class ScheduleDraft:
    config_id: str
    kind: str
    start: datetime
    interval: int = 1
    weekdays: tuple[int, ...] = ()
    month: int | None = 0
    day: int | None = 1
    use_ordinal: bool = False
    ordinal: int | None = None
    weekday: int | None = None
    force_start: bool = False
    reuse_existing: bool = False
    run_elevated: bool = False
    enabled: bool = True

    def entry(self, name: str, now: datetime) -> ScheduleEntry:
        if not self.config_id or not name:
            raise ValueError(
                QCoreApplication.translate(
                    "ScheduleInterface", "Please select a configuration to schedule."
                )
            )
        return ScheduleEntry(
            entry_id=f"sched_{uuid4().hex}",
            config_id=self.config_id,
            name=name,
            schedule_type=self.kind,
            params=self._params(now),
            force_start=self.force_start,
            reuse_existing=self.reuse_existing,
            run_elevated=self.run_elevated,
            enabled=self.enabled,
            created_at=now,
        )

    def _params(self, now):
        start = self.start.replace(second=0, microsecond=0)
        if self.kind == SCHEDULE_SINGLE:
            if start <= now:
                raise ValueError(
                    QCoreApplication.translate(
                        "ScheduleInterface", "Please choose a future date and time."
                    )
                )
            return {"run_at": start.isoformat()}

        params = {
            "start_at": start.isoformat(),
            "hour": start.hour,
            "minute": start.minute,
        }
        if self.kind == SCHEDULE_DAILY and 1 <= self.interval <= 365:
            params["interval_days"] = self.interval
        elif self.kind == SCHEDULE_WEEKLY and 1 <= self.interval <= 52:
            if not self.weekdays or any(d not in range(7) for d in self.weekdays):
                raise ValueError(
                    QCoreApplication.translate(
                        "ScheduleInterface", "Please select at least one weekday."
                    )
                )
            params.update(interval_weeks=self.interval, weekdays=list(self.weekdays))
        elif self.kind == SCHEDULE_MONTHLY and self.month in range(13):
            params["month"] = self.month
            if self.use_ordinal:
                if self.ordinal not in range(5) or self.weekday not in range(7):
                    raise ValueError(
                        QCoreApplication.translate(
                            "ScheduleInterface", "Please select ordinal and weekday."
                        )
                    )
                params.update(ordinal=self.ordinal, weekday=self.weekday)
            else:
                # A leap day is valid even if the first year has no February 29.
                days = calendar.monthrange(2000, self.month)[1] if self.month else 31
                if self.day not in range(1, days + 1):
                    raise ValueError(
                        QCoreApplication.translate(
                            "ScheduleInterface",
                            "Please choose a valid day for this month.",
                        )
                    )
                params["month_day"] = self.day
        else:
            raise ValueError(
                QCoreApplication.translate(
                    "ScheduleInterface", "Please check the schedule interval."
                )
            )
        return params


@dataclass(frozen=True, slots=True)
class ScheduleRow:
    entry_id: str
    name: str
    kind: str
    pattern: str
    next_run: str
    flags: tuple[bool, bool, bool]
    enabled: bool


class ScheduleViewModel(QObject):
    configurations = Signal(object)
    rows = Signal(object)
    invalid = Signal(str)

    def __init__(self, configs, schedules, signals, parent=None):
        super().__init__(parent)
        self.api = schedules
        self._configs = configs
        self._names: dict[str, str] | None = None
        signals.schedules_changed.connect(self.show_entries)
        signals.config_changed.connect(self.refresh_configs)
        signals.config_added.connect(self.refresh_configs)
        signals.config_removed.connect(self.refresh_configs)

    @Slot()
    def refresh_configs(self):
        names = {
            str(config["item_id"]): str(config.get("name") or config["item_id"])
            for config in self._configs.list_configs()
            if config.get("item_id")
        }
        if self._names is None or list(self._names.items()) != list(names.items()):
            self._names = names
            self.configurations.emit(names)
            self.show_entries(self.api.get_schedules())

    def show_entries(self, entries):
        names = self._names or {}
        rows = []
        for task in entries:
            when = task.next_run
            if when and when.tzinfo:
                when = when.astimezone()
            rows.append(
                ScheduleRow(
                    task.entry_id,
                    names.get(task.config_id, task.name or ""),
                    self.api.format_entry_type(task),
                    self.api.format_entry_pattern(task),
                    when.strftime("%Y-%m-%d %H:%M") if when and task.enabled else "",
                    (task.force_start, task.reuse_existing, task.run_elevated),
                    task.enabled,
                )
            )
        self.rows.emit(rows)

    def submit(self, draft: ScheduleDraft):
        # The configuration may already be gone while the refresh signal is queued.
        self.refresh_configs()
        assert self._names is not None
        try:
            # OS calendar triggers are specified in local wall time.
            entry = draft.entry(
                self._names.get(draft.config_id, ""), datetime.now(tz=None)  # noqa: DTZ005
            )
        except ValueError as exc:
            self.invalid.emit(str(exc))
            return
        if self.api.add_schedule(entry) is not None:
            return entry.entry_id
        return None
