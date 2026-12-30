"""Drain desktop services once, even if Qt quits during an ordinary close."""

import asyncio
import logging

logger = logging.getLogger(__name__)


class DesktopShutdown:
    def __init__(self, coordinator, preview, archives, updates, waiting):
        self.coordinator = coordinator
        self.preview = preview
        self.archives = archives
        self.updates = updates
        self.waiting = waiting
        self.started = False
        self.completed = False
        self._task = None

    def begin(self):
        if self.started:
            return
        self.started = True
        self.coordinator.begin_shutdown()
        self.updates.begin_shutdown()
        self.archives.cancel()

    async def wait(self):
        self.begin()
        if self.completed:
            return
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._drain(), name="desktop-shutdown")
        # Losing the Qt caller does not cancel native release or file I/O.
        await asyncio.shield(self._task)

    async def _drain(self):
        deadline = asyncio.get_running_loop().call_later(5.0, self.waiting)
        try:
            results = await asyncio.gather(
                self.preview.close(),
                self._stop_instances(),
                self.archives.close(),
                return_exceptions=True,
            )
            self._check(results)
            results = await asyncio.gather(
                asyncio.to_thread(self.coordinator.runtime.stop_notification_thread),
                self.updates.close(),
                return_exceptions=True,
            )
            self._check(results)
            self.completed = True
        finally:
            deadline.cancel()

    async def _stop_instances(self):
        pending = await self.coordinator.close(timeout=5.0)
        if pending:
            logger.warning("仍在等待以下配置安全退出 %s", ", ".join(pending))
        await self.coordinator.close()

    @staticmethod
    def _check(results):
        for result in results:
            if isinstance(result, BaseException):
                raise result
