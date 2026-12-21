"""旧版 speedrun 配置（v1）到「运行规则」schema v2 的只读迁移。

迁移按**实际运行行为**为准；只有旧文档承诺、但旧代码明显写错的
``run_count(count=2..9998)`` 按文档意图修回为真正的周期限次（计划书 D9）。
"""

from __future__ import annotations

from typing import Any

from .config import (
    DEFAULT_CRON_EXPRESSION,
    MIGRATION_NOTICE_DEAD_RULE,
    NOTIFY_WHEN_ALLOWED,
    NOTIFY_WHEN_SKIPPED,
    PERIOD_DAILY,
    PERIODS,
    RULE_QUOTA,
    RULE_WINDOW,
    SOURCE_CRON,
    SOURCE_PERIODIC,
    WITHIN_ALLOW,
    WITHIN_BLOCK,
    default_rule,
)

_LEGACY_DEFAULT_TRIGGER = {
    "daily": {"hour_start": 0},
    "weekly": {"weekday": [1], "hour_start": 0},
    "monthly": {"day": [1], "hour_start": 0},
}

_LEGACY_DEFAULT_CONDITION = {
    "type": "always",
    "period": PERIOD_DAILY,
    "count": 1,
    "refresh_hour": 0,
    "weekdays": [1],
    "days": [1],
    "hour": 0,
    "expression": DEFAULT_CRON_EXPRESSION,
}


def _normalize_hour_value(raw_value: Any) -> int:
    try:
        hour = int(raw_value)
    except (TypeError, ValueError):
        return 0
    return max(0, hour) % 24


def _positive_int(value: Any, default: int = 1) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, number)


def _first_valid_int(values: Any, low: int, high: int, default: int) -> int:
    if not isinstance(values, (list, tuple)):
        values = [values]
    for item in values:
        try:
            number = int(item)
        except (TypeError, ValueError):
            continue
        if low <= number <= high:
            return number
    return default


def _valid_period(value: Any) -> str:
    period = str(value or PERIOD_DAILY).lower()
    return period if period in PERIODS else PERIOD_DAILY


def _condition_matches_default(condition: dict[str, Any]) -> bool:
    for key, value in _LEGACY_DEFAULT_CONDITION.items():
        if condition.get(key, value) != value:
            return False
    return True


def _has_non_default_legacy_fields(raw: dict[str, Any]) -> bool:
    if raw.get("mode") not in (None, "", "daily"):
        return True
    run_cfg = raw.get("run")
    if isinstance(run_cfg, dict):
        if run_cfg.get("count") not in (None, "", 1):
            return True
        if run_cfg.get("min_interval_hours") not in (None, "", 0, 0.0):
            return True
    trigger = raw.get("trigger")
    if not isinstance(trigger, dict):
        return False
    return trigger != _LEGACY_DEFAULT_TRIGGER


def build_legacy_condition(raw: dict[str, Any]) -> dict[str, Any]:
    """等价于旧版 ``build_condition_from_legacy``，不依赖已删除的 speedrun 包。"""
    mode = _valid_period(raw.get("mode"))
    run_cfg = raw.get("run") if isinstance(raw.get("run"), dict) else {}
    trigger = raw.get("trigger") if isinstance(raw.get("trigger"), dict) else {}
    mode_trigger = trigger.get(mode) if isinstance(trigger.get(mode), dict) else {}
    weekly = trigger.get("weekly") if isinstance(trigger.get("weekly"), dict) else {}
    monthly = trigger.get("monthly") if isinstance(trigger.get("monthly"), dict) else {}

    weekdays = weekly.get("weekday", [1]) if isinstance(weekly, dict) else [1]
    days = monthly.get("day", [1]) if isinstance(monthly, dict) else [1]
    refresh_hour = _normalize_hour_value(mode_trigger.get("hour_start", 0))
    return {
        "type": "run_count",
        "period": mode,
        "count": _positive_int(run_cfg.get("count"), 1),
        "refresh_hour": refresh_hour,
        "weekdays": weekdays if isinstance(weekdays, list) and weekdays else [1],
        "days": days if isinstance(days, list) and days else [1],
        "hour": refresh_hour,
        "expression": DEFAULT_CRON_EXPRESSION,
    }


def _select_legacy_condition(raw: dict[str, Any]) -> dict[str, Any]:
    condition = raw.get("condition")
    legacy_fields = _has_non_default_legacy_fields(raw)
    if isinstance(condition, dict) and condition:
        if not (legacy_fields and _condition_matches_default(condition)):
            return dict(condition)
    if legacy_fields:
        return build_legacy_condition(raw)
    if isinstance(condition, dict):
        return dict(condition)
    return {"type": "always"}


def _effective_action(raw: dict[str, Any]) -> tuple[str, bool, bool]:
    action = raw.get("action") if isinstance(raw.get("action"), dict) else {}
    action_type = str(action.get("type") or "normal_run").lower()
    notify_system = bool(action.get("notify", False))
    notify_external = bool(action.get("external_notify", False))
    if action_type == "notify":
        action_type = "normal_run"
        notify_system = True
    elif action_type == "external_notify":
        action_type = "normal_run"
        notify_external = True
    if action_type not in ("normal_run", "skip"):
        action_type = "normal_run"
    return action_type, notify_system, notify_external


def legacy_quota_baseline_eligible(raw: Any) -> bool:
    """旧运行记录能否作为新「周期限次」的本周期已用次数基线。"""
    if not isinstance(raw, dict):
        return False
    condition = _select_legacy_condition(raw)
    action_type, _, _ = _effective_action(raw)
    if str(condition.get("type") or "always") != "run_count":
        return False
    if action_type == "skip":
        return False
    return _positive_int(condition.get("count"), 1) == 1


def migrate_legacy_config(raw: Any) -> dict[str, Any]:
    """把旧配置翻译成未规范的 v2 形态（由 config.normalize_v2_config 收尾）。"""
    raw = raw if isinstance(raw, dict) else {}
    condition = _select_legacy_condition(raw)
    condition_type = str(condition.get("type") or "always").lower()
    action_type, notify_system, notify_external = _effective_action(raw)

    enabled = bool(raw.get("enabled", False))
    rule = default_rule()
    period = _valid_period(condition.get("period", raw.get("mode")))
    rule["period"] = period
    refresh_hour = _normalize_hour_value(
        condition.get("refresh_hour", condition.get("hour", 0))
    )
    rule["at"] = f"{refresh_hour:02d}:00"
    # 旧窗口固定为 24 小时：在新模型里用相同的结束时刻表示（相等即跨到次日、24 小时）。
    rule["end_at"] = rule["at"]
    rule["weekday"] = _first_valid_int(condition.get("weekdays"), 1, 7, 1)
    rule["day"] = _first_valid_int(condition.get("days"), 1, 31, 1)
    rule["expression"] = str(
        condition.get("expression") or DEFAULT_CRON_EXPRESSION
    ).strip() or DEFAULT_CRON_EXPRESSION

    notify = {
        "system": notify_system,
        "external": notify_external,
        # 旧语义是“条件命中时通知”：normal_run 命中=放行，skip 命中=跳过。
        "when": NOTIFY_WHEN_SKIPPED if action_type == "skip" else NOTIFY_WHEN_ALLOWED,
    }
    within = WITHIN_BLOCK if action_type == "skip" else WITHIN_ALLOW
    notice: str | None = None

    if condition_type == "run_count":
        target_count = _positive_int(condition.get("count"), 1)
        if action_type == "skip":
            if target_count <= 1:
                # 必死组合：旧行为永远不运行，无保留价值（计划书 D6）。
                enabled = False
                notice = MIGRATION_NOTICE_DEAD_RULE
            else:
                rule["type"] = RULE_WINDOW
                rule["source"] = SOURCE_PERIODIC
                rule["within"] = WITHIN_BLOCK
        elif target_count == 1:
            rule["type"] = RULE_QUOTA
            rule["limit"] = 1
        elif target_count == 9999:
            # 旧界面「每周期仅运行一次」关闭后的 24 小时窗口哨兵。
            rule["type"] = RULE_WINDOW
            rule["source"] = SOURCE_PERIODIC
            rule["within"] = WITHIN_ALLOW
            if period == "daily":
                # 每天一个 24 小时窗口无缝衔接 = 任何时刻都在窗口内，旧行为就是“永不限制”。
                enabled = False
        else:
            # 旧 interface 文档承诺的「每周期 N 次」，旧代码误走窗口分支（D9）。
            rule["type"] = RULE_QUOTA
            rule["limit"] = target_count
    elif condition_type == "cron":
        rule["type"] = RULE_WINDOW
        rule["source"] = SOURCE_CRON
        rule["within"] = within
    elif condition_type == "after_time":
        rule["type"] = RULE_WINDOW
        rule["source"] = SOURCE_CRON
        rule["within"] = within
        hour = _normalize_hour_value(condition.get("hour", 0))
        rule["expression"] = f"0 {hour} * * *"
    elif condition_type == "weekday":
        weekdays = condition.get("weekdays")
        if not isinstance(weekdays, (list, tuple)):
            weekdays = [weekdays]
        valid_days = sorted({int(d) % 7 for d in weekdays if str(d).lstrip("-").isdigit() and 1 <= int(d) <= 7})
        if valid_days:
            rule["type"] = RULE_WINDOW
            rule["source"] = SOURCE_CRON
            rule["within"] = within
            rule["expression"] = "0 0 * * " + ",".join(str(d) for d in valid_days)
        else:
            enabled = False
    elif condition_type == "month_day":
        days = condition.get("days")
        if not isinstance(days, (list, tuple)):
            days = [days]
        valid_month_days = sorted(
            {
                int(d)
                for d in days
                if str(d).lstrip("-").isdigit() and 1 <= int(d) <= 31
            }
        )
        if valid_month_days:
            rule["type"] = RULE_WINDOW
            rule["source"] = SOURCE_CRON
            rule["within"] = within
            rule["expression"] = (
                "0 0 " + ",".join(str(d) for d in valid_month_days) + " * *"
            )
        else:
            enabled = False
    else:
        # always 以及未知类型：旧行为就是始终放行（或引擎未知时放行），统一为不限制。
        if condition_type == "always" and action_type == "skip":
            notice = MIGRATION_NOTICE_DEAD_RULE
        enabled = False

    migrated = {
        "schema": 2,
        "enabled": enabled,
        "rule": rule,
        "notify": notify,
    }
    if notice is not None:
        migrated["migration_notice"] = notice
    return migrated


__all__ = [
    "build_legacy_condition",
    "legacy_quota_baseline_eligible",
    "migrate_legacy_config",
]
