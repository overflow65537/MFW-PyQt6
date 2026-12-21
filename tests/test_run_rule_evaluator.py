from __future__ import annotations

from datetime import datetime

from app.core.run_rule import (
    CODE_DISABLED,
    CODE_INVALID_RULE,
    CODE_QUOTA_AVAILABLE,
    CODE_QUOTA_EXHAUSTED,
    CODE_WINDOW_ALLOWED,
    CODE_WINDOW_SKIPPED,
    append_success,
    default_run_rule_config,
    default_state,
    evaluate_run_rule,
    normalize_run_rule_config,
)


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


def test_disabled_rule_always_allows_without_touching_counts():
    config = default_run_rule_config()
    decision = evaluate_run_rule(config, default_state(), datetime(2026, 1, 1, 0, 0))
    assert decision.allow is True
    assert decision.code == CODE_DISABLED


def test_quota_daily_0500_limit_1_boundaries():
    config = make_config(type="quota", period="daily", at="05:00", limit=1)
    state = state_with(datetime(2026, 12, 20, 5, 10))

    before_boundary = evaluate_run_rule(
        config, state, datetime(2026, 12, 21, 4, 59, 59)
    )
    assert before_boundary.allow is False
    assert before_boundary.code == CODE_QUOTA_EXHAUSTED
    assert before_boundary.period_start == datetime(2026, 12, 20, 5, 0)
    assert before_boundary.next_change == datetime(2026, 12, 21, 5, 0)
    assert before_boundary.used == 1

    at_boundary = evaluate_run_rule(config, state, datetime(2026, 12, 21, 5, 0, 0))
    assert at_boundary.allow is True
    assert at_boundary.code == CODE_QUOTA_AVAILABLE
    assert at_boundary.period_start == datetime(2026, 12, 21, 5, 0)
    assert at_boundary.used == 0
    assert at_boundary.limit == 1

    after_success = state_with(
        datetime(2026, 12, 20, 5, 10), datetime(2026, 12, 21, 5, 0, 1)
    )
    used = evaluate_run_rule(config, after_success, datetime(2026, 12, 21, 5, 10))
    assert used.allow is False
    assert used.used == 1
    assert used.next_change == datetime(2026, 12, 22, 5, 0)

    still_used = evaluate_run_rule(
        config, after_success, datetime(2026, 12, 22, 4, 59, 59)
    )
    assert still_used.allow is False
    next_day = evaluate_run_rule(config, after_success, datetime(2026, 12, 22, 5, 0))
    assert next_day.allow is True


def test_quota_limit_n_allows_until_exhausted():
    config = make_config(type="quota", period="daily", at="00:00", limit=3)
    base = datetime(2026, 12, 21, 12, 0)
    for count in range(3):
        times = [base.replace(hour=8 + i) for i in range(count)]
        decision = evaluate_run_rule(config, state_with(*times), base)
        assert decision.allow is True
        assert decision.used == count
    times = [base.replace(hour=8 + i) for i in range(3)]
    decision = evaluate_run_rule(config, state_with(*times), datetime(2026, 12, 21, 13))
    assert decision.allow is False
    assert decision.used == 3


def test_quota_ignores_successes_from_previous_period():
    config = make_config(type="quota", period="weekly", at="05:00", weekday=2, limit=1)
    # Tuesday 2024-01-16 05:00 starts a new weekly period.
    state = state_with(datetime(2024, 1, 10, 8, 0))
    decision = evaluate_run_rule(config, state, datetime(2024, 1, 16, 5, 0))
    assert decision.allow is True
    assert decision.used == 0
    assert decision.period_start == datetime(2024, 1, 16, 5, 0)
    # Monday 04:59 still belongs to the previous week.
    previous = evaluate_run_rule(config, state, datetime(2024, 1, 15, 4, 59))
    assert previous.allow is False
    assert previous.used == 1
    assert previous.period_start == datetime(2024, 1, 9, 5, 0)


def test_quota_monthly_uses_clamped_period_start():
    config = make_config(type="quota", period="monthly", at="05:00", day=31, limit=1)
    state = state_with(datetime(2024, 2, 10, 8, 0))
    assert evaluate_run_rule(config, state, datetime(2024, 2, 15, 9, 0)).allow is False
    decision = evaluate_run_rule(config, state, datetime(2024, 2, 29, 5, 0))
    assert decision.allow is True
    assert decision.period_start == datetime(2024, 2, 29, 5, 0)
    assert decision.next_change == datetime(2024, 3, 31, 5, 0)


def test_window_daily_2200_to_0600_allow():
    config = make_config(
        type="window",
        source="periodic",
        within="allow",
        period="daily",
        at="22:00",
        end_at="06:00",
    )
    outside = evaluate_run_rule(config, default_state(), datetime(2026, 12, 21, 21, 59, 59))
    assert outside.allow is False
    assert outside.code == CODE_WINDOW_SKIPPED
    assert outside.in_window is False
    assert outside.window_start == datetime(2026, 12, 20, 22, 0)
    assert outside.window_end == datetime(2026, 12, 21, 6, 0)
    assert outside.next_change == datetime(2026, 12, 21, 22, 0)

    inside = evaluate_run_rule(config, default_state(), datetime(2026, 12, 21, 22, 0))
    assert inside.allow is True
    assert inside.code == CODE_WINDOW_ALLOWED
    assert inside.in_window is True
    assert inside.window_start == datetime(2026, 12, 21, 22, 0)
    assert inside.window_end == datetime(2026, 12, 22, 6, 0)
    assert inside.next_change == inside.window_end

    early_morning = evaluate_run_rule(
        config, default_state(), datetime(2026, 12, 22, 5, 59, 59)
    )
    assert early_morning.allow is True
    assert early_morning.in_window is True

    just_after = evaluate_run_rule(config, default_state(), datetime(2026, 12, 22, 6, 0))
    assert just_after.allow is False
    assert just_after.in_window is False
    assert just_after.next_change == datetime(2026, 12, 22, 22, 0)


def test_window_daily_2200_to_0600_block_inverts_the_result():
    config = make_config(
        type="window",
        source="periodic",
        within="block",
        period="daily",
        at="22:00",
        end_at="06:00",
    )
    inside = evaluate_run_rule(config, default_state(), datetime(2026, 12, 21, 23, 0))
    assert inside.in_window is True
    assert inside.allow is False
    outside = evaluate_run_rule(config, default_state(), datetime(2026, 12, 22, 12, 0))
    assert outside.in_window is False
    assert outside.allow is True
    assert outside.code == CODE_WINDOW_ALLOWED


def test_daily_window_start_equal_end_means_24_hours():
    allow = make_config(
        type="window", source="periodic", within="allow", period="daily", at="05:00", end_at="05:00"
    )
    block = make_config(
        type="window", source="periodic", within="block", period="daily", at="05:00", end_at="05:00"
    )
    for moment in (datetime(2026, 12, 21, 4, 0), datetime(2026, 12, 21, 23, 0)):
        assert evaluate_run_rule(allow, default_state(), moment).allow is True
        block_decision = evaluate_run_rule(block, default_state(), moment)
        assert block_decision.allow is False
        assert block_decision.in_window is True


def test_weekly_window_crosses_to_next_day():
    config = make_config(
        type="window",
        source="periodic",
        within="allow",
        period="weekly",
        weekday=2,
        at="22:00",
        end_at="06:00",
    )
    inside = evaluate_run_rule(config, default_state(), datetime(2024, 1, 17, 1, 0))
    # 2024-01-16 is Tuesday, so this is Wednesday early morning in Tuesday's window.
    assert inside.allow is True
    assert inside.window_start == datetime(2024, 1, 16, 22, 0)
    assert inside.window_end == datetime(2024, 1, 17, 6, 0)

    outside = evaluate_run_rule(config, default_state(), datetime(2024, 1, 17, 6, 0))
    assert outside.allow is False
    assert outside.window_start == datetime(2024, 1, 16, 22, 0)
    assert outside.next_change == datetime(2024, 1, 23, 22, 0)

    monday = evaluate_run_rule(config, default_state(), datetime(2024, 1, 15, 12, 0))
    assert monday.allow is False
    assert monday.next_change == datetime(2024, 1, 16, 22, 0)

    start = evaluate_run_rule(config, default_state(), datetime(2024, 1, 16, 22, 0))
    assert start.allow is True


def test_monthly_window_can_cross_month_boundary():
    config = make_config(
        type="window",
        source="periodic",
        within="allow",
        period="monthly",
        day=31,
        at="22:00",
        end_at="06:00",
    )
    # 2024-01-31 22:00 -> 2024-02-01 06:00, clamped day 31 exists in January.
    inside = evaluate_run_rule(config, default_state(), datetime(2024, 2, 1, 1, 0))
    assert inside.allow is True
    assert inside.window_start == datetime(2024, 1, 31, 22, 0)
    assert inside.window_end == datetime(2024, 2, 1, 6, 0)

    outside = evaluate_run_rule(config, default_state(), datetime(2024, 2, 1, 6, 0))
    assert outside.allow is False
    assert outside.next_change == datetime(2024, 2, 29, 22, 0)

    feb29 = evaluate_run_rule(config, default_state(), datetime(2024, 2, 29, 23, 0))
    assert feb29.allow is True
    assert feb29.window_end == datetime(2024, 3, 1, 6, 0)


def test_cron_window_keeps_sticky_day_semantics():
    config = make_config(
        type="window", source="cron", within="allow", expression="0 5 * * *"
    )
    assert evaluate_run_rule(config, default_state(), datetime(2026, 12, 21, 4, 59)).allow is False
    at_fire = evaluate_run_rule(config, default_state(), datetime(2026, 12, 21, 5, 0))
    assert at_fire.allow is True
    assert at_fire.in_window is True
    assert at_fire.window_start == datetime(2026, 12, 21, 5, 0)
    assert at_fire.window_end == datetime(2026, 12, 22, 0, 0)
    assert evaluate_run_rule(config, default_state(), datetime(2026, 12, 21, 23, 59)).allow is True
    after_midnight = evaluate_run_rule(config, default_state(), datetime(2026, 12, 22, 0, 0))
    assert after_midnight.allow is False
    assert after_midnight.next_fire == datetime(2026, 12, 22, 5, 0)


def test_cron_window_block_inverts_and_multiple_fires_stay_matched():
    block = make_config(
        type="window", source="cron", within="block", expression="0 5 * * *"
    )
    assert evaluate_run_rule(block, default_state(), datetime(2026, 12, 21, 6, 0)).allow is False
    assert evaluate_run_rule(block, default_state(), datetime(2026, 12, 21, 4, 0)).allow is True

    multiple = make_config(
        type="window", source="cron", within="allow", expression="0 5,12 * * *"
    )
    decision = evaluate_run_rule(multiple, default_state(), datetime(2026, 12, 21, 10, 0))
    assert decision.allow is True
    assert decision.in_window is True


def test_invalid_cron_is_invalid_rule_and_allows_with_warning_code():
    config = make_config(
        type="window", source="cron", within="allow", expression="not a cron"
    )
    decision = evaluate_run_rule(config, default_state(), datetime(2026, 12, 21, 10, 0))
    assert decision.code == CODE_INVALID_RULE
    assert decision.allow is True
    assert decision.error == "invalid_cron"


def test_missing_croniter_is_invalid_rule(monkeypatch):
    import app.core.run_rule.periods as periods

    monkeypatch.setattr(periods, "_croniter_class", lambda: None)
    config = make_config(
        type="window", source="cron", within="allow", expression="0 5 * * *"
    )
    decision = evaluate_run_rule(config, default_state(), datetime(2026, 12, 21, 10, 0))
    assert decision.code == CODE_INVALID_RULE
    assert decision.allow is True
    assert decision.error == "croniter_missing"


def test_switching_to_quota_uses_factual_success_history():
    # Runs that happened while a time-window rule was active are still facts.
    state = state_with(
        datetime(2026, 12, 21, 8, 0), datetime(2026, 12, 21, 9, 0)
    )
    quota = make_config(type="quota", period="daily", at="00:00", limit=1)
    decision = evaluate_run_rule(quota, state, datetime(2026, 12, 21, 10, 0))
    assert decision.allow is False
    assert decision.used == 2


def test_decision_does_not_mutate_state():
    config = make_config(type="quota", period="daily", at="05:00", limit=1)
    state = state_with(datetime(2026, 12, 21, 5, 10))
    snapshot = repr(state)
    evaluate_run_rule(config, state, datetime(2026, 12, 21, 6, 0))
    assert repr(state) == snapshot
