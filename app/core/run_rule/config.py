"""运行规则的配置模型（schema v2）。

对外只有两种规则：

- ``quota``：每个周期最多成功运行 N 次。
- ``window``：在某个时段内允许运行或禁止运行（不计数）。

旧版 speedrun 配置（``condition`` / ``action`` / ``mode`` / ``trigger`` / ``run``）
通过 :func:`normalize_run_rule_config` 自动迁移，调用方只需要和一个结构打交道。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from .periods import normalize_at

SCHEMA_VERSION = 2

RULE_QUOTA = "quota"
RULE_WINDOW = "window"
RULE_TYPES = (RULE_QUOTA, RULE_WINDOW)

PERIOD_DAILY = "daily"
PERIOD_WEEKLY = "weekly"
PERIOD_MONTHLY = "monthly"
PERIODS = (PERIOD_DAILY, PERIOD_WEEKLY, PERIOD_MONTHLY)

SOURCE_PERIODIC = "periodic"
SOURCE_CRON = "cron"
WINDOW_SOURCES = (SOURCE_PERIODIC, SOURCE_CRON)

WITHIN_ALLOW = "allow"
WITHIN_BLOCK = "block"
WITHIN_VALUES = (WITHIN_ALLOW, WITHIN_BLOCK)

NOTIFY_WHEN_SKIPPED = "skipped"
NOTIFY_WHEN_ALLOWED = "allowed"
NOTIFY_WHEN_VALUES = (NOTIFY_WHEN_SKIPPED, NOTIFY_WHEN_ALLOWED)

DEFAULT_CRON_EXPRESSION = "0 9 * * *"

LIMIT_MIN = 1
LIMIT_MAX = 999

MIGRATION_NOTICE_DEAD_RULE = "legacy_never_run_now_unrestricted"


def default_rule() -> dict[str, Any]:
    return {
        "type": RULE_QUOTA,
        "period": PERIOD_DAILY,
        "at": "00:00",
        "end_at": "00:00",
        "weekday": 1,
        "day": 1,
        "limit": 1,
        "source": SOURCE_PERIODIC,
        "expression": DEFAULT_CRON_EXPRESSION,
        "within": WITHIN_ALLOW,
    }


def default_notify() -> dict[str, Any]:
    return {"system": False, "external": False, "when": NOTIFY_WHEN_SKIPPED}


def default_run_rule_config() -> dict[str, Any]:
    return {
        "schema": SCHEMA_VERSION,
        "enabled": False,
        "rule": default_rule(),
        "notify": default_notify(),
    }


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _int_in_range(value: Any, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if number < low or number > high:
        return default
    return number


def normalize_expression(value: Any) -> str:
    if value is None:
        return DEFAULT_CRON_EXPRESSION
    expression = str(value).strip()
    return expression or DEFAULT_CRON_EXPRESSION


def normalize_rule(raw: Any) -> dict[str, Any]:
    """规范化 v2 ``rule`` 对象；非法值回退到安全默认值。"""
    rule = default_rule()
    if not isinstance(raw, dict):
        return rule

    rule_type = str(raw.get("type", RULE_QUOTA) or RULE_QUOTA).lower()
    rule["type"] = rule_type if rule_type in RULE_TYPES else RULE_QUOTA

    period = str(raw.get("period", PERIOD_DAILY) or PERIOD_DAILY).lower()
    rule["period"] = period if period in PERIODS else PERIOD_DAILY

    rule["at"] = normalize_at(raw.get("at", "00:00"), default="00:00")
    rule["end_at"] = normalize_at(raw.get("end_at", "00:00"), default="00:00")
    rule["weekday"] = _int_in_range(raw.get("weekday", 1), 1, 7, 1)
    rule["day"] = _int_in_range(raw.get("day", 1), 1, 31, 1)
    rule["limit"] = _int_in_range(raw.get("limit", 1), LIMIT_MIN, LIMIT_MAX, 1)

    source = str(raw.get("source", SOURCE_PERIODIC) or SOURCE_PERIODIC).lower()
    rule["source"] = source if source in WINDOW_SOURCES else SOURCE_PERIODIC
    rule["expression"] = normalize_expression(raw.get("expression"))

    within = str(raw.get("within", WITHIN_ALLOW) or WITHIN_ALLOW).lower()
    rule["within"] = within if within in WITHIN_VALUES else WITHIN_ALLOW
    return rule


def normalize_notify(raw: Any) -> dict[str, Any]:
    notify = default_notify()
    if not isinstance(raw, dict):
        return notify
    notify["system"] = _as_bool(raw.get("system", False))
    notify["external"] = _as_bool(raw.get("external", False))
    when = str(raw.get("when", NOTIFY_WHEN_SKIPPED) or NOTIFY_WHEN_SKIPPED).lower()
    notify["when"] = when if when in NOTIFY_WHEN_VALUES else NOTIFY_WHEN_SKIPPED
    return notify


def normalize_v2_config(raw: dict[str, Any]) -> dict[str, Any]:
    normalized = {
        "schema": SCHEMA_VERSION,
        "enabled": _as_bool(raw.get("enabled", False)),
        "rule": normalize_rule(raw.get("rule")),
        "notify": normalize_notify(raw.get("notify")),
    }
    notice = raw.get("migration_notice")
    if isinstance(notice, str) and notice.strip():
        normalized["migration_notice"] = notice.strip()
    return normalized


def is_v2_config(raw: Any) -> bool:
    return isinstance(raw, dict) and (
        raw.get("schema") == SCHEMA_VERSION or isinstance(raw.get("rule"), dict)
    )


def normalize_run_rule_config(raw: Any) -> dict[str, Any]:
    """把任意历史形态的运行规则配置规范化为 schema v2。"""
    if not isinstance(raw, dict):
        return default_run_rule_config()
    if is_v2_config(raw):
        return normalize_v2_config(raw)
    # 延迟导入避免与 legacy 的循环依赖：legacy 反过来需要 config 的常量与规范化。
    from .legacy import migrate_legacy_config

    return normalize_v2_config(migrate_legacy_config(raw))


def merge_run_rule_configs(
    base: dict[str, Any] | None, override: dict[str, Any] | None
) -> dict[str, Any]:
    """合并两份配置（均为规范化后的 v2）。override 优先。"""
    merged = deepcopy(base) if isinstance(base, dict) else default_run_rule_config()
    # 只允许「保存下来的配置」携带迁移提示；interface 默认值里的提示不跟到用户配置上。
    merged.pop("migration_notice", None)
    if not isinstance(override, dict):
        return normalize_v2_config(merged)

    if override.get("enabled") is not None:
        merged["enabled"] = override.get("enabled")
    override_rule = override.get("rule")
    if isinstance(override_rule, dict):
        merged_rule = dict(merged.get("rule") or {})
        merged_rule.update(override_rule)
        merged["rule"] = merged_rule
    override_notify = override.get("notify")
    if isinstance(override_notify, dict):
        merged_notify = dict(merged.get("notify") or {})
        merged_notify.update(override_notify)
        merged["notify"] = merged_notify
    notice = override.get("migration_notice")
    if isinstance(notice, str) and notice.strip():
        merged["migration_notice"] = notice.strip()
    return normalize_v2_config(merged)


__all__ = [
    "SCHEMA_VERSION",
    "RULE_QUOTA",
    "RULE_WINDOW",
    "RULE_TYPES",
    "PERIOD_DAILY",
    "PERIOD_WEEKLY",
    "PERIOD_MONTHLY",
    "PERIODS",
    "SOURCE_PERIODIC",
    "SOURCE_CRON",
    "WITHIN_ALLOW",
    "WITHIN_BLOCK",
    "NOTIFY_WHEN_SKIPPED",
    "NOTIFY_WHEN_ALLOWED",
    "DEFAULT_CRON_EXPRESSION",
    "LIMIT_MIN",
    "LIMIT_MAX",
    "MIGRATION_NOTICE_DEAD_RULE",
    "default_rule",
    "default_notify",
    "default_run_rule_config",
    "normalize_expression",
    "normalize_rule",
    "normalize_notify",
    "normalize_v2_config",
    "normalize_run_rule_config",
    "is_v2_config",
    "merge_run_rule_configs",
]
