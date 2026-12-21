"""运行规则的纯求值器：给定配置、成功记录与当前时间，返回放行决定。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

from .config import (
    RULE_QUOTA,
    RULE_WINDOW,
    SOURCE_CRON,
    WITHIN_BLOCK,
    normalize_run_rule_config,
)
from .periods import (
    cron_problem,
    current_period_start,
    first_cron_fire_of_day,
    next_cron_fire,
    next_period_start,
    parse_at,
    window_duration_minutes,
)
from .state import used_count_since

# 判定结果代码（界面与日志只翻译这些代码，不自己重新算规则）
CODE_DISABLED = "disabled"
CODE_QUOTA_AVAILABLE = "quota_available"
CODE_QUOTA_EXHAUSTED = "quota_exhausted"
CODE_WINDOW_ALLOWED = "window_allowed"
CODE_WINDOW_SKIPPED = "window_skipped"
CODE_INVALID_RULE = "invalid_rule"


@dataclass(frozen=True)
class RunRuleDecision:
    allow: bool
    code: str
    rule_type: str = RULE_QUOTA
    within: str | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    window_start: datetime | None = None
    window_end: datetime | None = None
    in_window: bool | None = None
    used: int = 0
    limit: int | None = None
    next_change: datetime | None = None
    next_fire: datetime | None = None
    expression: str | None = None
    error: str | None = None


def _tomorrow_midnight(now: datetime) -> datetime:
    return datetime.combine(now.date() + timedelta(days=1), time.min)


def _today_midnight(now: datetime) -> datetime:
    return datetime.combine(now.date(), time.min)


def evaluate_run_rule(
    config: dict[str, Any],
    state: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> RunRuleDecision:
    """求值一次，不修改 config / state，不读取系统时钟以外的东西。"""
    now = now or datetime.now()
    cfg = normalize_run_rule_config(config)
    if not cfg["enabled"]:
        return RunRuleDecision(allow=True, code=CODE_DISABLED)

    rule = cfg["rule"]
    rule_type = rule["type"]
    if rule_type == RULE_QUOTA:
        hour, minute = parse_at(rule["at"])
        period_start = current_period_start(
            now,
            rule["period"],
            hour,
            minute,
            weekday=rule["weekday"],
            day=rule["day"],
        )
        period_end = next_period_start(
            period_start, rule["period"], hour, minute, day=rule["day"]
        )
        used = used_count_since(state or {}, period_start)
        limit = rule["limit"]
        allow = used < limit
        return RunRuleDecision(
            allow=allow,
            code=CODE_QUOTA_AVAILABLE if allow else CODE_QUOTA_EXHAUSTED,
            rule_type=RULE_QUOTA,
            period_start=period_start,
            period_end=period_end,
            used=used,
            limit=limit,
            next_change=period_end,
        )

    if rule_type == RULE_WINDOW and rule["source"] == SOURCE_CRON:
        expression = rule["expression"]
        problem = cron_problem(expression)
        if problem is not None:
            # 计划书 D5：无效规则不能悄悄变成「永远跳过」。
            return RunRuleDecision(
                allow=True,
                code=CODE_INVALID_RULE,
                rule_type=RULE_WINDOW,
                within=rule["within"],
                expression=expression,
                error=problem,
            )
        first_fire = first_cron_fire_of_day(expression, now)
        matched = first_fire is not None and first_fire <= now
        allow = matched if rule["within"] == "allow" else not matched
        return RunRuleDecision(
            allow=allow,
            code=CODE_WINDOW_ALLOWED if allow else CODE_WINDOW_SKIPPED,
            rule_type=RULE_WINDOW,
            within=rule["within"],
            period_start=_today_midnight(now),
            period_end=_tomorrow_midnight(now),
            window_start=first_fire,
            window_end=_tomorrow_midnight(now),
            in_window=matched,
            next_change=_tomorrow_midnight(now),
            next_fire=next_cron_fire(expression, now),
            expression=expression,
        )

    # 时段限制：按周期的时段 [窗口起点, 窗口终点)
    # 结束时刻不晚于开始时刻表示跨到次日（相等即 24 小时）。
    hour, minute = parse_at(rule["at"])
    period_start = current_period_start(
        now,
        rule["period"],
        hour,
        minute,
        weekday=rule["weekday"],
        day=rule["day"],
    )
    window_end = period_start + timedelta(
        minutes=window_duration_minutes(rule["at"], rule["end_at"])
    )
    period_end = next_period_start(
        period_start, rule["period"], hour, minute, day=rule["day"]
    )
    in_window = period_start <= now < window_end
    allow = in_window if rule["within"] == "allow" else not in_window
    return RunRuleDecision(
        allow=allow,
        code=CODE_WINDOW_ALLOWED if allow else CODE_WINDOW_SKIPPED,
        rule_type=RULE_WINDOW,
        within=rule["within"],
        period_start=period_start,
        period_end=period_end,
        window_start=period_start,
        window_end=window_end,
        in_window=in_window,
        next_change=window_end if in_window else period_end,
    )


def format_decision_zh(decision: RunRuleDecision) -> str:
    """给日志与通知用的中文说明（界面另有本地化文案）。"""
    if decision.code == CODE_DISABLED:
        return "运行规则未启用，允许运行"
    if decision.code == CODE_INVALID_RULE:
        reason = (
            "Cron 表达式不合法"
            if decision.error == "invalid_cron"
            else "缺少 croniter，无法计算 Cron"
        )
        return f"运行规则无效（{reason}），按不限制放行"
    if decision.code == CODE_QUOTA_AVAILABLE:
        return f"本周期已运行 {decision.used} 次，未达上限 {decision.limit} 次"
    if decision.code == CODE_QUOTA_EXHAUSTED:
        return f"本周期已运行 {decision.used} 次，已达上限 {decision.limit} 次"
    if decision.rule_type == RULE_WINDOW:
        if decision.within == WITHIN_BLOCK:
            return (
                "当前在禁止运行的时段内"
                if decision.in_window
                else "当前不在禁止运行的时段内"
            )
        return (
            "当前在允许运行的时段内"
            if decision.in_window
            else "当前不在允许运行的时段内"
        )
    return "允许运行" if decision.allow else "跳过"


__all__ = [
    "RunRuleDecision",
    "CODE_DISABLED",
    "CODE_QUOTA_AVAILABLE",
    "CODE_QUOTA_EXHAUSTED",
    "CODE_WINDOW_ALLOWED",
    "CODE_WINDOW_SKIPPED",
    "CODE_INVALID_RULE",
    "evaluate_run_rule",
    "format_decision_zh",
]
