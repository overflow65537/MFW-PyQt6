from __future__ import annotations

from datetime import datetime

from app.core.run_rule import (
    STATE_KEY,
    append_success,
    default_state,
    evaluate_run_rule,
    migrate_legacy_state,
    migrate_task_state,
    normalize_run_rule_config,
    normalize_state,
    used_count_since,
)


LEGACY_QUOTA_CONFIG = {
    "enabled": True,
    "condition": {
        "type": "run_count",
        "period": "daily",
        "count": 1,
        "refresh_hour": 5,
        "weekdays": [1],
        "days": [1],
        "hour": 5,
        "expression": "0 9 * * *",
    },
    "action": {"type": "normal_run", "notify": False, "external_notify": False},
}

OLD_STATE = {
    "last_runtime": ["2026-12-21T05:10:00"],
    "remaining_count": 0,
    "run_count": 1,
    "period_key": "daily:2026-12-21T05:00:00",
    "period_start": "2026-12-21T05:00:00",
}


def test_default_and_normalized_state_shape():
    assert default_state() == {"schema": 2, "successes": [], "legacy_baseline": None}
    assert normalize_state(None) == default_state()
    state = normalize_state(
        {
            "successes": [
                "2026-12-21T06:00:00",
                "not a time",
                123,
                "2026-12-21T05:00:00",
            ],
            "legacy_baseline": {"period_start": "2026-12-21T05:00:00", "count": 2},
        }
    )
    assert state["successes"] == [
        "2026-12-21T05:00:00",
        "2026-12-21T06:00:00",
    ]
    assert state["legacy_baseline"] == {
        "period_start": "2026-12-21T05:00:00",
        "count": 2,
    }


def test_append_success_returns_new_state_and_counts_from_period_start():
    state = default_state()
    next_state = append_success(state, datetime(2026, 12, 21, 5, 10))
    assert state["successes"] == []
    assert next_state["successes"] == ["2026-12-21T05:10:00"]

    next_state = append_success(next_state, datetime(2026, 12, 21, 4, 0))
    start = datetime(2026, 12, 21, 5, 0)
    assert used_count_since(next_state, start) == 1
    assert used_count_since(next_state, datetime(2026, 12, 21, 0, 0)) == 2
    assert (
        used_count_since(next_state, datetime(2026, 12, 22, 5, 0)) == 0
    )


def test_legacy_baseline_is_only_counted_for_matching_period():
    state = {
        "schema": 2,
        "successes": ["2026-12-21T05:30:00"],
        "legacy_baseline": {"period_start": "2026-12-21T05:00:00", "count": 2},
    }
    assert used_count_since(state, datetime(2026, 12, 21, 5, 0)) == 3
    assert used_count_since(state, datetime(2026, 12, 22, 5, 0)) == 0


def test_legacy_quota_state_migrates_current_period_baseline():
    state = migrate_legacy_state(OLD_STATE, LEGACY_QUOTA_CONFIG)
    assert state["successes"] == []
    assert state["legacy_baseline"] == {
        "period_start": "2026-12-21T05:00:00",
        "count": 1,
    }
    config = normalize_run_rule_config(LEGACY_QUOTA_CONFIG)
    decision = evaluate_run_rule(config, state, datetime(2026, 12, 21, 6, 0))
    assert decision.allow is False
    assert decision.used == 1
    next_period = evaluate_run_rule(config, state, datetime(2026, 12, 22, 5, 0))
    assert next_period.allow is True
    assert next_period.used == 0


def test_legacy_window_or_cron_state_does_not_create_quota_baseline():
    for condition, action in (
        ({"type": "run_count", "count": 9999, "refresh_hour": 5}, {"type": "normal_run"}),
        ({"type": "run_count", "count": 1, "refresh_hour": 5}, {"type": "skip"}),
        ({"type": "cron", "expression": "0 5 * * *"}, {"type": "normal_run"}),
    ):
        config = {"enabled": True, "condition": condition, "action": action}
        state = migrate_legacy_state(OLD_STATE, config)
        assert state["legacy_baseline"] is None


def test_legacy_state_ignores_run_count_when_last_runtime_before_period():
    old = dict(OLD_STATE, last_runtime=["2026-12-20T05:10:00"])
    state = migrate_legacy_state(old, LEGACY_QUOTA_CONFIG)
    assert state["legacy_baseline"] is None


def test_migrate_task_state_moves_old_state_to_new_key():
    option = {
        "_speedrun_config": LEGACY_QUOTA_CONFIG,
        "_speedrun_state": OLD_STATE,
    }
    assert migrate_task_state(option, LEGACY_QUOTA_CONFIG) is True
    assert STATE_KEY in option
    assert "_speedrun_state" not in option
    assert option[STATE_KEY]["legacy_baseline"]["count"] == 1

    option2 = {"_run_rule_state": default_state(), "_speedrun_state": OLD_STATE}
    assert migrate_task_state(option2, LEGACY_QUOTA_CONFIG) is True
    assert "_speedrun_state" not in option2
    assert option2[STATE_KEY]["successes"] == []


def test_migrate_task_state_noop_without_state():
    option = {"_speedrun_config": LEGACY_QUOTA_CONFIG}
    assert migrate_task_state(option, LEGACY_QUOTA_CONFIG) is False
    assert STATE_KEY not in option
