from app.desktop.facade._snapshot import snapshot
from app.desktop.schedule_service import (
    SCHEDULE_DAILY,
    SCHEDULE_MONTHLY,
    SCHEDULE_SINGLE,
    SCHEDULE_WEEKLY,
    ScheduleEntry,
    ScheduleService,
)


class ScheduleFacade:
    """计划任务域的显式 API。"""

    def __init__(self, service: ScheduleService) -> None:
        self._service = service

    @property
    def loaded(self) -> bool:
        return self._service.loaded

    @property
    def busy(self) -> bool:
        return self._service.busy

    @property
    def supports_disabled(self) -> bool:
        return self._service.supports_disabled

    @property
    def status_changed(self):
        return self._service.status_changed

    def ensure_loaded(self):
        return self._service.ensure_loaded()

    def get_schedules(self) -> list[ScheduleEntry]:
        return snapshot(self._service.get_schedules())

    def format_entry_type(self, entry: ScheduleEntry) -> str:
        return self._service.format_entry_type(snapshot(entry))

    def format_entry_pattern(self, entry: ScheduleEntry) -> str:
        return self._service.format_entry_pattern(snapshot(entry))

    def add_schedule(self, entry: ScheduleEntry):
        return self._service.add_schedule(snapshot(entry))

    def remove_schedule(self, entry_id: str):
        return self._service.remove_schedule(entry_id)

    def set_schedule_enabled(self, entry_id: str, enabled: bool):
        return self._service.set_schedule_enabled(entry_id, enabled)


__all__ = [
    "SCHEDULE_DAILY",
    "SCHEDULE_MONTHLY",
    "SCHEDULE_SINGLE",
    "SCHEDULE_WEEKLY",
    "ScheduleEntry",
    "ScheduleFacade",
]
