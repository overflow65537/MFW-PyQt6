"""Process desktop-only completion actions after Core has released its lease."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
import os
import shlex
import subprocess
import sys

from app.common.signal_bus import signalBus
from app.core.config.locks import ConfigBusy
from app.core.device.targets import target_lock, window_owner
from app.core.model import Outcome, RunResult
from app.core.runner.maafw import MaaFW
from app.desktop.notifications import tr
from app.utils.controller_utils import ControllerHelper
from app.utils.notice import send_thread


def _shutdown():
    if sys.platform == "win32":
        cmd = ["shutdown", "/s", "/t", "0"]
    elif sys.platform == "darwin":
        cmd = ["sudo", "-n", "shutdown", "-h", "now"]
    else:
        cmd = ["shutdown", "-h", "now"]
    subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL)


def close_target(target):
    """Called with the target reserved. Return a predicate for waiting on exit."""
    if target["platform"] == "win32":
        hwnd = int(target["hwnd"])
        owner = target.get("owner_pid")
        if not owner or owner == os.getpid() or owner != window_owner(hwnd):
            return None
        if ControllerHelper.close_win32_window(hwnd):
            return lambda: window_owner(hwnd) == owner
        return None
    if target["platform"] != "adb":
        return None

    address = target["address"]
    path = target.get("adb_path")
    extras = target.get("extras", {})
    mumu, ld = extras.get("mumu", {}), extras.get("ld", {})
    name = target.get("device_name", "").lower()
    if mumu.get("enable") or "mumu" in name:
        port = address.rsplit(":", 1)[-1].rsplit("-", 1)[-1]
        ok = ControllerHelper.close_mumu(
            path,
            port if port.isdecimal() else None,
            index=mumu.get("index"),
            mumu_install_path=mumu.get("path"),
        )
    elif ld.get("enable") or "ldplayer" in name:
        ok = ControllerHelper.close_ldplayer(path, ld.get("pid"))
    else:
        return None
    if ok:
        return lambda: any(d.address == address for d in MaaFW.detect_adb())
    return None


class PostActionHandler:
    """Owned by one accepted run. All settings are from that run's snapshot."""

    def __init__(self, manager, log, stop: asyncio.Event):
        self.manager = manager
        self.log = log
        self.stop = stop

    async def _delay(self, seconds):
        try:
            await asyncio.wait_for(self.stop.wait(), seconds)
        except TimeoutError:
            return False
        return True

    async def _close(self, target):
        if not target.get("identity"):
            self.log(
                "WARNING", tr("Cannot identify this run's device. Leaving it open.")
            )
            return
        try:
            with target_lock(target["identity"]):
                alive = await asyncio.to_thread(close_target, target)
                if not alive:
                    self.log(
                        "WARNING", tr("Cannot verify the target. Leaving it open.")
                    )
                    return
                loop = asyncio.get_running_loop()
                until = loop.time() + 10
                while await asyncio.to_thread(alive):
                    if loop.time() >= until:
                        self.log(
                            "WARNING", tr("Timed out waiting for the device to close")
                        )
                        return
                    if await self._delay(0.25):
                        return
        except ConfigBusy:
            self.log("WARNING", tr("Device is in use. Leaving it open."))

    async def _program(self, settings):
        executable = str(settings.get("program_path") or "").strip()
        if not executable:
            self.log("WARNING", tr("No program specified for the post-run action"))
            return
        args = settings.get("program_args") or ""
        if isinstance(args, str):
            args = shlex.split(args, posix=os.name != "nt")
            if os.name == "nt":
                args = [
                    a[1:-1] if a.startswith('"') and a.endswith('"') else a
                    for a in args
                ]
        process = await asyncio.to_thread(
            subprocess.Popen, [executable, *args], cwd=self.manager.root, close_fds=True
        )
        # On app exit, leave a user-started program alone and cancel the chain.
        while process.poll() is None:
            if await self._delay(0.2):
                return
        if process.returncode:
            self.log(
                "WARNING",
                tr("Post-run program exited with code {}").format(process.returncode),
            )

    async def _terminal(self, key, shutdown):
        if not send_thread.is_idle():
            self.log(
                "INFO",
                tr("Notifications are being sent, please wait up to {} seconds").format(
                    10
                ),
            )
            if not await asyncio.to_thread(send_thread.wait_until_idle, 10):
                self.log("WARNING", tr("Timed out waiting for notifications"))
        if self.stop.is_set() or self.manager.closing:
            return
        try:
            # Reserve identities only for the final decision. A run that started
            # during notification delivery (including a CLI run) takes priority.
            with ExitStack() as locks:
                for config_id in self.manager.repo.list_configs():
                    locks.enter_context(self.manager.repo.execution(config_id))
                if not self.manager.reserve_exit(key):
                    raise ConfigBusy(key)
                if shutdown:
                    try:
                        await asyncio.to_thread(_shutdown)
                    except Exception:
                        self.manager.release_exit()
                        raise
                else:
                    signalBus.desktop_exit_requested.emit()
        except ConfigBusy:
            self.log(
                "WARNING",
                tr("Another task or preview is active. Skipped exit or shutdown."),
            )

    async def run(self, settings, result: RunResult, elapsed: float) -> str | None:
        if (
            not settings
            or settings.get("none")
            or self.stop.is_set()
            or result.mode.task_id
            or not result.started
            or not result.tasks
            or result.stop_requested
            or result.outcome == Outcome.CANCELLED
            or (not result.ok and not settings.get("always_run"))
            or result.cleanup_errors
        ):
            return None
        if not any(
            settings.get(key)
            for key in (
                "close_controller",
                "run_program",
                "run_other",
                "close_software",
                "shutdown",
            )
        ):
            return None
        if elapsed < 3:
            self.log(
                "WARNING",
                tr(
                    "Task flow ran for {elapsed:.1f} seconds, which is less than "
                    "{minimum:.0f} seconds. Post-actions were skipped."
                ).format(elapsed=elapsed, minimum=3),
            )
            return None
        for key, action, arg in (
            ("close_controller", self._close, result.device),
            ("run_program", self._program, settings),
        ):
            if not self.stop.is_set() and settings.get(key):
                try:
                    await action(arg)
                except Exception as exc:
                    self.log("WARNING", f"{key} · {type(exc).__name__}")
        if self.stop.is_set():
            return None
        if settings.get("run_other"):
            target = str(settings.get("target_config") or "").strip()
            if not target:
                self.log("WARNING", tr("No next configuration selected"))
            elif not await self._delay(0.5):
                return target
        elif settings.get("close_software") or settings.get("shutdown"):
            await self._terminal(result.config_id, not settings.get("close_software"))
        return None
