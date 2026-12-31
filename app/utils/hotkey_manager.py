"""
全局快捷键管理器，负责注册系统级组合键并调度任务启动/停止。
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from typing import Any

from app.common.config import cfg
from app.utils.logger import logger

try:
    import keyboard
except ImportError:  # pragma: no cover
    keyboard = None

# keyboard has different backends and reports unsupported OS APIs at registration.
_HOOK_ERRORS = (
    OSError,
    ValueError,
    LookupError,
    RuntimeError,
    ImportError,
    TypeError,
    AttributeError,
)

MODIFIER_MAP = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "shift": "shift",
    "win": "windows",
    "windows": "windows",
    "meta": "windows",
    "cmd": "command",
    "command": "command",
    "super": "windows",
}

KEY_ALIASES = {
    "`": "grave",
    "grave": "grave",
    "tilde": "grave",
    "backtick": "grave",
    "esc": "esc",
    "escape": "esc",
    "ret": "enter",
    "return": "enter",
    "enter": "enter",
    "space": "space",
    "spacebar": "space",
    "del": "delete",
    "delete": "delete",
    "tab": "tab",
    "capslock": "caps lock",
    "pageup": "page up",
    "pagedown": "page down",
    "home": "home",
    "end": "end",
    "insert": "insert",
    "printscreen": "print screen",
    "prtsc": "print screen",
    "left": "left",
    "right": "right",
    "up": "up",
    "down": "down",
}


class GlobalHotkeyManager:
    """负责将配置中的组合键注册为 keyboard 事件，并在触发时调度对应协程。"""

    def __init__(self, loop: asyncio.AbstractEventLoop | None):
        self._loop = loop
        self._registered_hotkeys = {}
        self._closing = False
        self._keyboard: Any = keyboard
        self._start_factory: Callable[[], object] | None = None
        self._stop_factory: Callable[[], object] | None = None
        self._permission_available: bool | None = (
            None  # None 表示未检测，True/False 表示检测结果
        )

    def setup(
        self,
        start_factory: Callable[[], object],
        stop_factory: Callable[[], object],
    ) -> bool:
        self._start_factory = start_factory
        self._stop_factory = stop_factory
        if not self.available:
            return False
        outcomes = [
            self.change(action, cfg.get(item), persist=False)
            for action, item in (
                ("start", cfg.start_task_shortcut),
                ("stop", cfg.stop_task_shortcut),
            )
        ]
        return all(result == "saved" for result in outcomes)

    @property
    def available(self):
        return bool(
            self._keyboard
            and self._loop
            and not self._closing
            and self.check_permission()
        )

    def check_permission(self) -> bool:
        """检测 macOS/Linux 平台是否有权限使用全局快捷键。

        Returns:
            bool: True 表示有权限或不需要权限（Windows），False 表示无权限
        """
        # Windows 平台不需要权限检测
        if sys.platform == "win32":
            return True

        # 如果已经检测过，直接返回结果
        if self._permission_available is not None:
            return self._permission_available

        if not self._keyboard:
            self._permission_available = False
            return False

        # macOS/Linux 平台需要尝试注册一个测试快捷键来检测权限
        if sys.platform in ("darwin", "linux"):
            try:
                # 尝试注册一个测试快捷键
                test_hotkey = self._keyboard.add_hotkey(
                    "ctrl+shift+alt+f12",  # 使用一个不太可能被使用的组合键
                    lambda: None,
                    suppress=False,
                )
                # 如果成功注册，立即移除
                self._keyboard.remove_hotkey(test_hotkey)
                self._permission_available = True
                logger.info("全局快捷键权限检测成功")
                return True
            except _HOOK_ERRORS as exc:
                # 注册失败通常表示权限不足
                self._permission_available = False
                logger.warning("全局快捷键权限检测失败: %s", exc)
                return False

        # 其他平台默认返回 True
        self._permission_available = True
        return True

    def change(self, action: str, combination: str, *, persist: bool = True) -> str:
        """Keep the working registration until the replacement is usable and saved."""
        if not self.available:
            return "denied"
        item, other, factory = {
            "start": (
                cfg.start_task_shortcut,
                cfg.stop_task_shortcut,
                self._start_factory,
            ),
            "stop": (
                cfg.stop_task_shortcut,
                cfg.start_task_shortcut,
                self._stop_factory,
            ),
        }[action]
        key = self.normalize(combination)
        if not key or not factory:
            return "invalid"
        other_key = self.normalize(cfg.get(other) or "")
        if other_key and set(key.split("+")) == set(other_key.split("+")):
            return "conflict"
        existing = self._registered_hotkeys.get(action)
        if existing and existing[0] == key:
            return "saved"
        handler = self._make_handler(action, factory)
        try:
            handle = self._keyboard.add_hotkey(key, handler, suppress=False)
        except _HOOK_ERRORS:
            logger.exception("注册全局快捷键失败 (%s)", action)
            return "conflict"
        previous = cfg.get(item)
        if persist:
            try:
                cfg.set(item, key)
            except (OSError, ValueError, RuntimeError, TypeError):
                self._remove(handle)
                cfg.set(item, previous, save=False)
                logger.exception("保存快捷键失败 (%s)", action)
                return "failed"
        self._registered_hotkeys[action] = (key, handle, handler)
        if existing:
            self._remove(existing[1])
        return "saved"

    def _remove(self, handle):
        try:
            self._keyboard.remove_hotkey(handle)
        except _HOOK_ERRORS:
            logger.exception("卸载快捷键失败")

    def shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
        for _, handle, _ in self._registered_hotkeys.values():
            self._remove(handle)
        self._registered_hotkeys.clear()
        if self._keyboard:
            try:
                self._keyboard.unhook_all()
            except _HOOK_ERRORS:
                logger.exception("卸载 keyboard 钩子失败")

    def _make_handler(
        self, label: str, coro_factory: Callable[[], object]
    ) -> Callable[[], None]:
        def submit():
            current = self._registered_hotkeys.get(label)
            if self._closing or not current or current[2] is not _handler:
                return
            # The keyboard hook is on a native thread. Resolve the target and
            # flush forms on qasync before scheduling any application work.
            try:
                result = coro_factory()
                if asyncio.iscoroutine(result):
                    asyncio.create_task(result)
            except (OSError, ValueError, RuntimeError, TypeError):
                logger.exception("Hotkey %s dispatch failed", label)

        def _handler():
            if self._loop and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(submit)

        return _handler

    @staticmethod
    def normalize(raw: str) -> str | None:
        """把用户输入的组合键（如 \"Ctrl+`\"）转换为 keyboard 库支持的格式。"""
        tokens = [
            token.strip() for token in raw.replace(",", "+").split("+") if token.strip()
        ]
        if not tokens:
            return None

        normalized: list[str] = []
        for token in tokens[:-1]:
            modifier = MODIFIER_MAP.get(token.lower(), token.lower())
            if modifier not in {"ctrl", "alt", "shift", "windows", "command"}:
                logger.warning("组合键中不支持的修饰键：%s", token)
                return None
            if modifier not in normalized:
                normalized.append(modifier)

        key_token = tokens[-1].lower()
        key = KEY_ALIASES.get(key_token, key_token)
        if not key:
            return None

        modifier_keys = {"ctrl", "alt", "shift", "windows", "command"}
        if key in MODIFIER_MAP or key in modifier_keys:
            logger.warning("组合键必须包含一个非修饰键：%s", raw)
            return None

        if not normalized:
            return key

        normalized.append(key)
        return "+".join(normalized)
