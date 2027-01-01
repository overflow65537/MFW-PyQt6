"""Pure startup decisions for handling an already-running application."""

import asyncio
import logging
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from enum import StrEnum

from mfw_cli import StartupOptions

logger = logging.getLogger(__name__)


class ExistingInstanceAction(StrEnum):
    START = "start"
    REUSE = "reuse"
    RESTART = "restart"
    ACTIVATE = "activate"


class ReuseExistingCommand(StrEnum):
    ACTIVATE = "activate"
    SWITCH_CONFIG = "switch_config"
    RUN = "run"


def decide_existing_instance_action(
    *,
    existing_instance: bool,
    reuse_existing: bool,
    force_restart: bool,
) -> ExistingInstanceAction:
    """Resolve CLI flags without performing process or IPC side effects."""
    if not existing_instance:
        return ExistingInstanceAction.START
    if reuse_existing:
        return ExistingInstanceAction.REUSE
    if force_restart:
        return ExistingInstanceAction.RESTART
    return ExistingInstanceAction.ACTIVATE


def decide_reuse_existing_command(
    *,
    direct_run: bool,
    config_id: str | None,
) -> ReuseExistingCommand:
    """Choose the IPC command used to reuse an already-running instance.

    Reusing an instance is a process-selection policy, not an instruction to
    start tasks. Task execution remains exclusively controlled by
    ``--direct-run``.
    """
    if direct_run:
        return ReuseExistingCommand.RUN
    if config_id:
        return ReuseExistingCommand.SWITCH_CONFIG
    return ReuseExistingCommand.ACTIVATE


def reuse_instance(client, options: StartupOptions) -> int:
    """A rejected command must never fall through to desktop replacement."""
    command = decide_reuse_existing_command(
        direct_run=options.direct_run, config_id=options.config_id
    )
    try:
        if command == ReuseExistingCommand.RUN:
            response = client.run(
                options.config_id, force_restart=options.force_restart
            )
        elif command == ReuseExistingCommand.SWITCH_CONFIG:
            response = client.switch_config(options.config_id)
        else:
            response = client.activate()

        if response.succeeded:
            logger.info("已有实例已接收复用请求: %s", command)
            return 0
        if response.status == "busy":
            logger.info("已有实例忙碌，跳过复用请求: %s", command)
            return 2
        logger.warning(
            "复用请求失败: %s %s %s", command, response.status, response.code
        )
        return 1
    except Exception:
        logger.exception("复用已有实例失败")
        return 3


class Recovery(StrEnum):
    ACQUIRED = "acquired"
    ACTIVATED = "activated"
    CHANGED = "changed"
    FAILED = "failed"


async def recover_instance(
    guard,
    owner,
    action: ExistingInstanceAction,
    *,
    closing: Callable[[], AbstractContextManager] = nullcontext,
    timeout: float = 10.0,
    clock=time.monotonic,
    sleep=asyncio.sleep,
) -> Recovery:
    """Handle one competing owner. A successful acquisition is never released here."""
    if action == ExistingInstanceAction.ACTIVATE:
        for attempt in range(3):
            if attempt:
                await sleep(0.4)
            if await asyncio.to_thread(guard.try_activate):
                return Recovery.ACTIVATED

    async def wait_for_lock(seconds):
        deadline = clock() + max(seconds, 0.0)
        while True:
            if guard.acquire():
                return Recovery.ACQUIRED
            if guard.owner() != owner:
                return Recovery.CHANGED
            remaining = deadline - clock()
            if remaining <= 0:
                return Recovery.FAILED
            await sleep(min(0.25, remaining))

    with closing():
        # The old owner may already have exited during activation or a dialog.
        if guard.acquire():
            return Recovery.ACQUIRED
        if not await asyncio.to_thread(guard.shutdown_owner, owner):
            # The socket preflight may have acquired the lock itself.
            return Recovery.ACQUIRED if guard.acquire() else Recovery.CHANGED
        result = await wait_for_lock(timeout)
        if result != Recovery.FAILED:
            return result
        terminated = await asyncio.to_thread(guard.terminate_owner, owner)
        return await wait_for_lock(5.0 if terminated else 0.0)
