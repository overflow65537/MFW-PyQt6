"""周期边界与 Cron 时刻计算。

这里不依赖配置对象，只接受原始参数，方便单测直接注入时间。
所有时间都是本机本地时间（naive ``datetime``），与现有任务执行日志一致。
"""

from __future__ import annotations

import calendar
from datetime import datetime, time, timedelta
from typing import Any

def normalize_at(value: Any, default: str = "00:00") -> str:
    """把 ``HH:MM`` / ``H`` / 小时整数规范成 ``HH:MM``。"""
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        hour = int(value)
        if 0 <= hour < 24 and float(value) == hour:
            return f"{hour:02d}:00"
        return default
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return default
        parts = text.split(":")
        if len(parts) not in (1, 2, 3):
            return default
        try:
            numbers = [int(part) for part in parts]
        except ValueError:
            return default
        hour = numbers[0]
        minute = numbers[1] if len(numbers) >= 2 else 0
        second = numbers[2] if len(numbers) >= 3 else 0
        if not (0 <= hour < 24 and 0 <= minute < 60 and 0 <= second < 60):
            return default
        return f"{hour:02d}:{minute:02d}"
    if isinstance(value, time):
        return f"{value.hour:02d}:{value.minute:02d}"
    return default


def parse_at(value: Any) -> tuple[int, int]:
    normalized = normalize_at(value)
    hour_text, minute_text = normalized.split(":", 1)
    return int(hour_text), int(minute_text)


def window_duration_minutes(start_at: Any, end_at: Any) -> int:
    """时段长度（分钟）：结束时刻不晚于开始时刻时视为跨到次日，相等即 24 小时。"""
    start_hour, start_minute = parse_at(start_at)
    end_hour, end_minute = parse_at(end_at)
    start_total = start_hour * 60 + start_minute
    end_total = end_hour * 60 + end_minute
    if end_total > start_total:
        return end_total - start_total
    return 24 * 60 - start_total + end_total


def _month_candidate(
    year: int, month: int, day: int, hour: int, minute: int
) -> datetime:
    last_day = calendar.monthrange(year, month)[1]
    safe_day = min(max(1, day), last_day)
    return datetime(year, month, safe_day, hour, minute)


def current_period_start(
    now: datetime,
    period: str,
    hour: int,
    minute: int,
    weekday: int = 1,
    day: int = 1,
) -> datetime:
    """返回包含 ``now`` 的当前周期起点（左闭右开）。"""
    if period == "weekly":
        candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        days_back = (candidate.isoweekday() - weekday) % 7
        start = candidate - timedelta(days=days_back)
        if start > now:
            start -= timedelta(days=7)
        return start

    if period == "monthly":
        candidate = _month_candidate(now.year, now.month, day, hour, minute)
        if candidate > now:
            year, month = (now.year - 1, 12) if now.month == 1 else (now.year, now.month - 1)
            candidate = _month_candidate(year, month, day, hour, minute)
        return candidate

    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if now < candidate:
        candidate -= timedelta(days=1)
    return candidate


def next_period_start(
    period_start: datetime,
    period: str,
    hour: int,
    minute: int,
    day: int = 1,
) -> datetime:
    """返回 ``period_start`` 之后的下一个周期起点。"""
    if period == "weekly":
        return period_start + timedelta(days=7)
    if period == "monthly":
        year, month = period_start.year, period_start.month + 1
        if month > 12:
            year, month = year + 1, 1
        return _month_candidate(year, month, day, hour, minute)
    return period_start + timedelta(days=1)


# ---------------------------------------------------------------------------
# Cron（沿用旧版语义：当天到达过任一触发时刻后，余下时间都算“在时段内”）
# ---------------------------------------------------------------------------


def _croniter_class():
    try:
        from croniter import croniter
    except ImportError:
        return None
    return croniter


def cron_problem(expression: str) -> str | None:
    """返回 Cron 表达式的问题代码；没问题返回 None。"""
    croniter = _croniter_class()
    if croniter is None:
        return "croniter_missing"
    try:
        if not croniter.is_valid(expression):
            return "invalid_cron"
    except Exception:
        return "invalid_cron"
    return None


def first_cron_fire_of_day(expression: str, now: datetime) -> datetime | None:
    """返回 ``now`` 所在自然日的第一个 Cron 触发时刻；当天没有则 None。"""
    croniter = _croniter_class()
    if croniter is None:
        return None
    try:
        if not croniter.is_valid(expression):
            return None
        start_of_day = datetime.combine(now.date(), time.min) - timedelta(seconds=1)
        candidate = croniter(expression, start_of_day).get_next(datetime)
    except Exception:
        return None
    if candidate.date() != now.date():
        return None
    return candidate


def cron_matches(expression: str, now: datetime) -> bool:
    """当天触发时刻已到（含正好那一秒）则命中，并在当天剩余时间保持命中。"""
    first = first_cron_fire_of_day(expression, now)
    return first is not None and first <= now


def next_cron_fire(expression: str, now: datetime) -> datetime | None:
    """返回严格晚于 ``now`` 的下一个 Cron 触发时刻。"""
    croniter = _croniter_class()
    if croniter is None:
        return None
    try:
        if not croniter.is_valid(expression):
            return None
        return croniter(expression, now).get_next(datetime)
    except Exception:
        return None


__all__ = [
    "normalize_at",
    "parse_at",
    "window_duration_minutes",
    "current_period_start",
    "next_period_start",
    "cron_problem",
    "first_cron_fire_of_day",
    "cron_matches",
    "next_cron_fire",
]
