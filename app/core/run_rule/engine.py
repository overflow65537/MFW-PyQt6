"""把纯求值器接到任务对象上的少量状态/记录辅助函数。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from app.core.item import TaskItem

from .config import normalize_run_rule_config
from .state import STATE_KEY, append_success, default_state, normalize_state


def get_task_run_rule_state(task: TaskItem) -> dict[str, Any]:
    option = task.task_option if isinstance(task.task_option, dict) else {}
    raw = option.get(STATE_KEY)
    if isinstance(raw, dict):
        return normalize_state(raw)
    return default_state()


def record_run_rule_success(
    task: TaskItem,
    config: dict[str, Any] | None,
    update_task: Callable[[TaskItem], Any],
    when: datetime | None = None,
) -> None:
    """仅由「任务成功完成且规则已启用」的路径调用，追加一条成功时间。"""
    cfg = normalize_run_rule_config(config)
    if not cfg.get("enabled"):
        return
    if not isinstance(task.task_option, dict):
        task.task_option = {}
    state = append_success(get_task_run_rule_state(task), when or datetime.now())
    task.task_option[STATE_KEY] = state
    update_task(task)


__all__ = ["get_task_run_rule_state", "record_run_rule_success"]
