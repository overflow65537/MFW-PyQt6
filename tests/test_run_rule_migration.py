from __future__ import annotations

from app.core.run_rule import (
    MIGRATION_NOTICE_DEAD_RULE,
    default_run_rule_config,
    merge_run_rule_configs,
    normalize_run_rule_config,
)
from app.core.item import TaskItem
from app.desktop.task_service import TaskService


def migrate(raw):
    return normalize_run_rule_config(raw)


def condition_config(condition, action="normal_run", **extra):
    return {
        "enabled": True,
        "condition": condition,
        "action": {"type": action},
        **extra,
    }


def test_always_migrates_to_unrestricted():
    for action in ("normal_run", "skip"):
        migrated = migrate(condition_config({"type": "always"}, action))
        assert migrated["enabled"] is False
    assert migrate({"enabled": True})["enabled"] is False


def test_run_count_one_normal_run_migrates_to_quota_limit_one():
    raw = condition_config(
        {
            "type": "run_count",
            "period": "daily",
            "count": 1,
            "refresh_hour": 5,
            "weekdays": [1],
            "days": [1],
        },
        "normal_run",
    )
    migrated = migrate(raw)
    assert migrated["enabled"] is True
    assert migrated["rule"]["type"] == "quota"
    assert migrated["rule"]["period"] == "daily"
    assert migrated["rule"]["at"] == "05:00"
    assert migrated["rule"]["limit"] == 1
    assert migrated["notify"]["when"] == "allowed"


def test_legacy_count_above_one_maps_to_quota_by_documented_intent():
    raw = condition_config(
        {"type": "run_count", "period": "weekly", "count": 2, "refresh_hour": 5, "weekdays": [2]},
        "normal_run",
    )
    migrated = migrate(raw)
    assert migrated["enabled"] is True
    assert migrated["rule"]["type"] == "quota"
    assert migrated["rule"]["limit"] == 2
    assert migrated["rule"]["period"] == "weekly"
    assert migrated["rule"]["weekday"] == 2


def test_legacy_window_sentinel_maps_to_24h_window():
    for period in ("weekly", "daily"):
        raw = condition_config(
            {
                "type": "run_count",
                "period": period,
                "count": 9999,
                "refresh_hour": 5,
                "weekdays": [2],
                "days": [3],
            },
            "normal_run",
        )
        migrated = migrate(raw)
        rule = migrated["rule"]
        assert rule["type"] == "window"
        assert rule["source"] == "periodic"
        assert rule["within"] == "allow"
        assert rule["at"] == "05:00"
        assert rule["end_at"] == "05:00"
        assert rule["weekday"] == 2  # 来源字段保留；仅 weekly 使用
        if period == "daily":
            # Every daily 24h window tiles the whole day: the old rule was “unrestricted”.
            assert migrated["enabled"] is False
        else:
            assert migrated["enabled"] is True


def test_legacy_window_sentinel_with_skip_maps_to_block():
    raw = condition_config(
        {"type": "run_count", "period": "daily", "count": 9999, "refresh_hour": 5},
        "skip",
    )
    migrated = migrate(raw)
    assert migrated["enabled"] is True
    assert migrated["rule"]["type"] == "window"
    assert migrated["rule"]["within"] == "block"
    assert migrated["rule"]["end_at"] == "05:00"
    assert migrated["notify"]["when"] == "skipped"


def test_dead_quota_once_plus_skip_migrates_to_unrestricted():
    raw = condition_config(
        {"type": "run_count", "period": "daily", "count": 1, "refresh_hour": 5},
        "skip",
    )
    migrated = migrate(raw)
    assert migrated["enabled"] is False
    assert migrated["migration_notice"] == MIGRATION_NOTICE_DEAD_RULE


def test_migration_notice_only_for_previously_never_running_rules():
    always_skip = migrate(condition_config({"type": "always"}, "skip"))
    assert always_skip["enabled"] is False
    assert always_skip["migration_notice"] == MIGRATION_NOTICE_DEAD_RULE
    assert "migration_notice" not in migrate(condition_config({"type": "always"}, "normal_run"))

    normal_quota = migrate(
        condition_config({"type": "run_count", "count": 1, "refresh_hour": 5}, "normal_run")
    )
    assert "migration_notice" not in normal_quota


def test_legacy_window_with_skip_and_count_above_one_is_block():
    raw = condition_config(
        {"type": "run_count", "period": "daily", "count": 2, "refresh_hour": 5},
        "skip",
    )
    migrated = migrate(raw)
    assert migrated["enabled"] is True
    assert migrated["rule"]["type"] == "window"
    assert migrated["rule"]["within"] == "block"


def test_cron_migrates_to_window_cron_source():
    for action, within in (("normal_run", "allow"), ("skip", "block")):
        raw = condition_config(
            {"type": "cron", "expression": "0 5 * * *"}, action, enabled=True
        )
        migrated = migrate(raw)
        assert migrated["enabled"] is True
        assert migrated["rule"]["type"] == "window"
        assert migrated["rule"]["source"] == "cron"
        assert migrated["rule"]["within"] == within
        assert migrated["rule"]["expression"] == "0 5 * * *"


def test_hidden_legacy_conditions_are_preserved_with_cron_equivalent():
    after_time = migrate(
        condition_config({"type": "after_time", "hour": 5}, "normal_run", enabled=True)
    )
    assert after_time["rule"]["type"] == "window"
    assert after_time["rule"]["source"] == "cron"
    assert after_time["rule"]["expression"] == "0 5 * * *"

    weekday = migrate(
        condition_config(
            {"type": "weekday", "weekdays": [1, 3, 7]}, "normal_run", enabled=True
        )
    )
    assert weekday["rule"]["expression"] == "0 0 * * 0,1,3"

    month_day = migrate(
        condition_config({"type": "month_day", "days": [1, 15]}, "normal_run", enabled=True)
    )
    assert month_day["rule"]["expression"] == "0 0 1,15 * *"


def test_legacy_interface_doc_example_migrates():
    raw = {
        "enabled": True,
        "mode": "weekly",
        "trigger": {"weekly": {"weekday": [2], "hour_start": 5}},
        "run": {"count": 2, "min_interval_hours": 24},
    }
    migrated = migrate(raw)
    assert migrated["enabled"] is True
    assert migrated["rule"]["type"] == "quota"
    assert migrated["rule"]["limit"] == 2
    assert migrated["rule"]["period"] == "weekly"
    assert migrated["rule"]["weekday"] == 2
    assert migrated["rule"]["at"] == "05:00"


def test_legacy_null_count_keeps_actual_old_behaviour_of_one():
    raw = {
        "enabled": True,
        "mode": "daily",
        "trigger": {"daily": {"hour_start": 5}},
        "run": {"count": None},
    }
    migrated = migrate(raw)
    assert migrated["rule"]["type"] == "quota"
    assert migrated["rule"]["limit"] == 1
    assert migrated["rule"]["at"] == "05:00"


def test_notify_fields_and_legacy_notify_action_type():
    raw = {
        "enabled": True,
        "condition": {"type": "run_count", "count": 1, "refresh_hour": 5},
        "action": {
            "type": "normal_run",
            "notify": True,
            "external_notify": True,
        },
    }
    migrated = migrate(raw)
    assert migrated["notify"] == {
        "system": True,
        "external": True,
        "when": "allowed",
    }

    legacy_notify = migrate(
        {"enabled": True, "condition": {"type": "cron", "expression": "0 5 * * *"}, "action": {"type": "notify"}}
    )
    assert legacy_notify["notify"]["system"] is True
    assert legacy_notify["notify"]["when"] == "allowed"


def test_new_v2_config_is_normalized_without_legacy_keys():
    raw = {
        "schema": 2,
        "enabled": True,
        "rule": {
            "type": "window",
            "source": "periodic",
            "within": "block",
            "period": "daily",
            "at": "22:00",
            "end_at": "06:00",
            "limit": 5000,
            "bogus": "dropped",
        },
        "notify": {"system": True, "external": False, "when": "allowed"},
    }
    normalized = normalize_run_rule_config(raw)
    assert normalized["schema"] == 2
    assert "condition" not in normalized and "action" not in normalized
    assert normalized["rule"]["end_at"] == "06:00"
    assert normalized["rule"]["limit"] == 1  # out of range -> default
    assert "bogus" not in normalized["rule"]
    assert normalized["notify"] == {"system": True, "external": False, "when": "allowed"}


def test_merge_interface_default_then_saved_override():
    interface_cfg = normalize_run_rule_config(
        {
            "schema": 2,
            "enabled": True,
            "rule": {"type": "quota", "period": "daily", "at": "05:00", "limit": 2},
            "notify": {"system": False, "external": False, "when": "skipped"},
        }
    )
    saved = normalize_run_rule_config(
        {
            "schema": 2,
            "enabled": True,
            "rule": {"type": "window", "source": "periodic", "within": "allow", "at": "22:00", "end_at": "06:00"},
            "notify": {"system": True},
        }
    )
    merged = merge_run_rule_configs(interface_cfg, saved)
    assert merged["rule"]["type"] == "window"
    assert merged["rule"]["at"] == "22:00"
    assert merged["rule"]["end_at"] == "06:00"
    assert merged["notify"]["system"] is True
    assert merged["notify"]["when"] == "skipped"


class _TaskServiceStub(TaskService):
    def __init__(self, interface):
        self.interface = interface
        self.saved: list[TaskItem] = []

    def update_task(self, task_data):
        self.saved.append(task_data)
        return True


def test_task_service_builds_v2_from_legacy_interface_config():
    service = _TaskServiceStub(
        {
            "task": [
                {
                    "name": "Task T",
                    "speedrun": {
                        "enabled": True,
                        "mode": "weekly",
                        "trigger": {"weekly": {"weekday": [2], "hour_start": 5}},
                        "run": {"count": 2},
                    },
                }
            ]
        }
    )
    config = service.build_speedrun_config("Task T", None)
    assert config["schema"] == 2
    assert config["enabled"] is True
    assert config["rule"]["type"] == "quota"
    assert config["rule"]["limit"] == 2
    assert config["rule"]["weekday"] == 2


def test_ensure_migrates_old_config_and_state_together():
    legacy_config = {
        "enabled": True,
        "condition": {
            "type": "run_count",
            "period": "daily",
            "count": 1,
            "refresh_hour": 5,
        },
        "action": {"type": "normal_run"},
    }
    old_state = {
        "last_runtime": ["2026-12-21T05:10:00"],
        "remaining_count": 0,
        "run_count": 1,
        "period_key": "daily:2026-12-21T05:00:00",
        "period_start": "2026-12-21T05:00:00",
    }
    service = _TaskServiceStub({"task": [{"name": "Task T"}]})
    task = TaskItem(
        name="Task T",
        item_id="task-t",
        is_checked=True,
        task_option={
            "_speedrun_config": legacy_config,
            "_speedrun_state": old_state,
        },
    )
    normalized = service.ensure_speedrun_config_for_task(task, persist=True)
    assert normalized["schema"] == 2
    assert normalized["rule"]["type"] == "quota"
    assert normalized["rule"]["limit"] == 1
    assert task.task_option["_speedrun_config"] == normalized
    assert "_speedrun_state" not in task.task_option
    assert task.task_option["_run_rule_state"]["legacy_baseline"] == {
        "period_start": "2026-12-21T05:00:00",
        "count": 1,
    }
    assert service.saved == [task]


def test_ensure_migrates_legacy_interface_default_when_no_saved_config():
    service = _TaskServiceStub({"task": [{"name": "Task T"}]})
    task = TaskItem(
        name="Task T",
        item_id="task-t",
        is_checked=True,
        task_option={},
    )
    config = service.ensure_speedrun_config_for_task(task, persist=False)
    assert config == default_run_rule_config()
    assert task.task_option["_speedrun_config"] == config
