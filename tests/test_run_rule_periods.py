from __future__ import annotations

from datetime import datetime
import importlib.util
from typing import NotRequired, TypedDict

import pytest

from app.core.run_rule import (
    cron_matches,
    cron_problem,
    current_period_start,
    first_cron_fire_of_day,
    next_cron_fire,
    next_period_start,
    normalize_at,
    parse_at,
    window_duration_minutes,
)

HAS_CRONITER = importlib.util.find_spec("croniter") is not None
requires_cron = pytest.mark.skipif(not HAS_CRONITER, reason="croniter not installed")


def test_normalize_at_accepts_hours_and_hh_mm():
    assert normalize_at("5:07") == "05:07"
    assert normalize_at("05:00:00") == "05:00"
    assert normalize_at("7") == "07:00"
    assert normalize_at(5) == "05:00"
    assert parse_at("05:07") == (5, 7)


@pytest.mark.parametrize("bad", ["25:00", "05:60", "", "abc", -1, 24, None])
def test_normalize_at_bad_values_use_default(bad):
    assert normalize_at(bad, default="00:00") == "00:00"


class _Period(TypedDict):
    period: str
    hour: int
    minute: int
    day: NotRequired[int]


def test_daily_period_boundaries_are_left_closed_right_open():
    at = _Period(period="daily", hour=5, minute=0)
    before = datetime(2026, 12, 21, 4, 59, 59)
    boundary = datetime(2026, 12, 21, 5, 0, 0)
    before_start = current_period_start(before, **at)
    start = current_period_start(boundary, **at)
    assert before_start == datetime(2026, 12, 20, 5, 0)
    assert start == datetime(2026, 12, 21, 5, 0)
    assert next_period_start(start, **at) == datetime(2026, 12, 22, 5, 0)


def test_weekly_period_uses_selected_weekday():
    # 2024-01-15 is Monday, 2024-01-16 is Tuesday.
    args = _Period(period="weekly", hour=5, minute=0)
    monday = datetime(2024, 1, 15, 10, 0)
    tuesday = datetime(2024, 1, 16, 5, 0)
    assert current_period_start(monday, weekday=2, **args) == datetime(2024, 1, 9, 5, 0)
    assert current_period_start(tuesday, weekday=2, **args) == datetime(2024, 1, 16, 5, 0)
    assert next_period_start(tuesday, **args) == datetime(2024, 1, 23, 5, 0)
    assert current_period_start(
        datetime(2024, 1, 16, 4, 59, 59), weekday=2, **args
    ) == datetime(2024, 1, 9, 5, 0)


def test_monthly_day_31_is_clamped_to_last_day_and_rolls_to_next_month():
    args = _Period(period="monthly", hour=5, minute=0, day=31)
    # Leap year: day 31 clamps to Feb 29.
    assert current_period_start(datetime(2024, 2, 15, 10), **args) == datetime(
        2024, 1, 31, 5
    )
    assert current_period_start(datetime(2024, 2, 29, 5), **args) == datetime(
        2024, 2, 29, 5
    )
    assert next_period_start(datetime(2024, 2, 29, 5), **args) == datetime(
        2024, 3, 31, 5
    )
    # Non-leap year clamps to Feb 28.
    assert current_period_start(datetime(2023, 2, 28, 12), **args) == datetime(
        2023, 2, 28, 5
    )
    assert next_period_start(datetime(2023, 2, 28, 5), **args) == datetime(
        2023, 3, 31, 5
    )


def test_monthly_wraps_across_year_boundary():
    args = _Period(period="monthly", hour=5, minute=0, day=1)
    now = datetime(2025, 1, 1, 4, 0)
    assert current_period_start(now, **args) == datetime(2024, 12, 1, 5)
    assert next_period_start(datetime(2024, 12, 1, 5), **args) == datetime(
        2025, 1, 1, 5
    )


def test_window_duration_minutes():
    assert window_duration_minutes("22:00", "06:00") == 8 * 60
    assert window_duration_minutes("05:00", "09:30") == 4 * 60 + 30
    assert window_duration_minutes("05:00", "05:00") == 24 * 60
    assert window_duration_minutes("05:00", "04:59") == 23 * 60 + 59


@requires_cron
def test_daily_cron_matches_after_scheduled_time_until_midnight():
    expression = "0 5 * * *"
    assert cron_matches(expression, datetime(2026, 12, 21, 4, 59, 59)) is False
    assert cron_matches(expression, datetime(2026, 12, 21, 5, 0, 0)) is True
    assert cron_matches(expression, datetime(2026, 12, 21, 23, 59, 59)) is True
    # Midnight resets: 05:00 of the same day is not "today" anymore.
    assert cron_matches(expression, datetime(2026, 12, 22, 0, 0, 0)) is False
    assert first_cron_fire_of_day(expression, datetime(2026, 12, 21, 4, 0)) == datetime(
        2026, 12, 21, 5, 0
    )


@requires_cron
def test_cron_with_multiple_daily_fires_stays_matched_after_first():
    expression = "0 5,12 * * *"
    assert cron_matches(expression, datetime(2026, 12, 21, 4, 59)) is False
    assert cron_matches(expression, datetime(2026, 12, 21, 5, 0)) is True
    assert cron_matches(expression, datetime(2026, 12, 21, 10, 0)) is True
    assert cron_matches(expression, datetime(2026, 12, 21, 12, 30)) is True


@requires_cron
def test_weekly_cron_matches_only_on_configured_weekday():
    # 2024-01-15 is Monday.
    assert cron_matches("0 9 * * 1", datetime(2024, 1, 15, 10, 0)) is True
    assert cron_matches("0 9 * * 1", datetime(2024, 1, 16, 10, 0)) is False


@requires_cron
def test_next_cron_fire_is_strictly_after_now():
    assert next_cron_fire("0 5 * * *", datetime(2026, 12, 21, 4, 0)) == datetime(
        2026, 12, 21, 5, 0
    )
    assert next_cron_fire("0 5 * * *", datetime(2026, 12, 21, 6, 0)) == datetime(
        2026, 12, 22, 5, 0
    )


@requires_cron
def test_invalid_cron_expression_is_reported():
    assert cron_problem("not a cron") == "invalid_cron"
    assert cron_problem("0 5 * * *") is None
    assert cron_matches("not a cron", datetime(2026, 12, 21, 10, 0)) is False
