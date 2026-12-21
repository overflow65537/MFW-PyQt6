"""运行规则的成功记录（schema v2）与旧状态迁移。

状态只记录「成功完成的自动运行发生在何时」。次数由时间戳历史推导，
不再维护会被不同规则串改的 ``run_count`` / ``remaining_count``。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .legacy import legacy_quota_baseline_eligible

STATE_KEY = "_run_rule_state"
LEGACY_STATE_KEY = "_speedrun_state"
STATE_SCHEMA_VERSION = 2
MAX_SUCCESS_ENTRIES = 2000


def default_state() -> dict[str, Any]:
    return {"schema": STATE_SCHEMA_VERSION, "successes": [], "legacy_baseline": None}


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo is not None else value
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            try:
                return datetime.fromtimestamp(float(text))
            except (TypeError, ValueError, OverflowError, OSError):
                return None
        if parsed.tzinfo is not None:
            parsed = parsed.replace(tzinfo=None)
        return parsed
    return None


def normalize_state(raw: Any) -> dict[str, Any]:
    state = default_state()
    if not isinstance(raw, dict):
        return state

    successes_raw = raw.get("successes")
    successes: list[str] = []
    if isinstance(successes_raw, list):
        parsed_items: list[tuple[datetime, str]] = []
        for item in successes_raw:
            if not isinstance(item, str):
                continue
            parsed = _parse_dt(item)
            if parsed is not None:
                parsed_items.append((parsed, parsed.isoformat()))
        parsed_items.sort(key=lambda entry: entry[0])
        successes = [entry[1] for entry in parsed_items[-MAX_SUCCESS_ENTRIES:]]
    state["successes"] = successes

    baseline = raw.get("legacy_baseline")
    if isinstance(baseline, dict):
        period_start = _parse_dt(baseline.get("period_start"))
        try:
            count = int(baseline.get("count", 0))
        except (TypeError, ValueError):
            count = 0
        if period_start is not None and count > 0:
            state["legacy_baseline"] = {
                "period_start": period_start.isoformat(),
                "count": count,
            }
    return state


def success_datetimes(state: Any) -> list[datetime]:
    normalized = state if isinstance(state, dict) else {}
    raw = normalized.get("successes") if isinstance(normalized, dict) else []
    if not isinstance(raw, list):
        return []
    parsed: list[datetime] = []
    for item in raw:
        dt = _parse_dt(item)
        if dt is not None:
            parsed.append(dt)
    parsed.sort()
    return parsed


def used_count_since(state: Any, period_start: datetime) -> int:
    """本周期起点（含）之后成功的次数，加上仅当前周期有效的旧基线。"""
    normalized = normalize_state(state)
    count = sum(1 for item in success_datetimes(normalized) if item >= period_start)
    baseline = normalized.get("legacy_baseline")
    if isinstance(baseline, dict):
        start = _parse_dt(baseline.get("period_start"))
        if start is not None and start == period_start:
            count += max(0, int(baseline.get("count", 0) or 0))
    return max(0, count)


def append_success(
    state: Any, when: datetime, max_entries: int = MAX_SUCCESS_ENTRIES
) -> dict[str, Any]:
    normalized = normalize_state(state)
    normalized["successes"].append(when.replace(tzinfo=None).isoformat())
    normalized["successes"] = normalized["successes"][-max_entries:]
    return normalized


def migrate_legacy_state(legacy_state: Any, legacy_config: Any) -> dict[str, Any]:
    """把旧 ``_speedrun_state`` 转成 v2 状态（只在旧版周期限次时保留本周期基线）。"""
    state = default_state()
    if not isinstance(legacy_state, dict):
        return state
    if not legacy_quota_baseline_eligible(legacy_config):
        return state

    try:
        run_count = int(legacy_state.get("run_count", 0) or 0)
    except (TypeError, ValueError):
        run_count = 0
    period_start = _parse_dt(legacy_state.get("period_start"))
    history_raw = legacy_state.get("last_runtime")
    if not isinstance(history_raw, list):
        history_raw = [history_raw]
    history = [dt for dt in (_parse_dt(item) for item in history_raw) if dt is not None]
    last_runtime = max(history) if history else None

    if (
        run_count > 0
        and period_start is not None
        and (last_runtime is None or last_runtime >= period_start)
    ):
        state["legacy_baseline"] = {
            "period_start": period_start.isoformat(),
            "count": run_count,
        }
    return state


def migrate_task_state(task_option: Any, old_config_raw: Any) -> bool:
    """把任务选项里的旧运行状态迁移到新 key；返回是否发生修改。"""
    if not isinstance(task_option, dict):
        return False
    changed = False

    raw_current = task_option.get(STATE_KEY)
    if isinstance(raw_current, dict):
        normalized = normalize_state(raw_current)
        if normalized != raw_current:
            task_option[STATE_KEY] = normalized
            changed = True
    elif isinstance(task_option.get(LEGACY_STATE_KEY), dict):
        task_option[STATE_KEY] = migrate_legacy_state(
            task_option.get(LEGACY_STATE_KEY), old_config_raw
        )
        changed = True

    if LEGACY_STATE_KEY in task_option:
        task_option.pop(LEGACY_STATE_KEY, None)
        changed = True
    return changed


__all__ = [
    "STATE_KEY",
    "LEGACY_STATE_KEY",
    "STATE_SCHEMA_VERSION",
    "MAX_SUCCESS_ENTRIES",
    "default_state",
    "normalize_state",
    "success_datetimes",
    "used_count_since",
    "append_success",
    "migrate_legacy_state",
    "migrate_task_state",
]
