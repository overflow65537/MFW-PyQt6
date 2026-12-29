"""PI 选项的取值和分支匹配规则。"""

from typing import Any


def switch_key(value: Any) -> str:
    """表单统一使用 Yes/No，兼容 PI 短名称与历史取值。"""
    key = str(value).strip().lower()
    if key in {"yes", "y", "true", "1", "on", "是"}:
        return "Yes"
    if key in {"no", "n", "false", "0", "off", "否"}:
        return "No"
    return str(value)
