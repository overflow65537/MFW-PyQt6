"""A single view subscription. Device ownership stays in Core."""

from __future__ import annotations

import asyncio

from app.core.model import CoreError
from app.utils.logger import logger


class MonitorSession:
    def __init__(self, endpoint, *, on_frame, on_ended):
        self.endpoint = endpoint
        self.on_frame = on_frame
        self.on_ended = on_ended
        self.auto = False
        self._subscription = None
        self._loop = None
        self._generation = 0
        self.frame = None

    @property
    def monitoring_active(self):
        return self._loop is not None

    async def start(self, *, auto):
        self.auto = auto
        self._generation += 1
        generation = self._generation
        subscription = await self.endpoint.subscribe(auto=auto)
        if generation != self._generation:
            await self.endpoint.unsubscribe(subscription)
            return False
        self._subscription = subscription
        self._loop = asyncio.create_task(self._consume(subscription))
        return True

    async def _consume(self, subscription):
        try:
            while self._subscription is subscription:
                frame = await subscription.next_frame()
                if self._subscription is subscription:
                    self.frame = frame
                    self.on_frame(frame.image)
        except CoreError as exc:
            if exc.code != "PREVIEW_CLOSED":
                logger.warning("Preview stopped: %s", exc.code)
        except (RuntimeError, ValueError, OSError, TypeError):
            logger.exception("Could not display preview")
        finally:
            if self._subscription is subscription:
                self._subscription = self.frame = None
                try:
                    await self.endpoint.unsubscribe(subscription)
                finally:
                    if self._loop is asyncio.current_task():
                        self._loop = None
                        self.on_ended()

    async def stop(self):
        self._generation += 1
        sub, self._subscription = self._subscription, None
        loop, self._loop = self._loop, None
        self.frame = None
        try:
            if sub is not None:
                await self.endpoint.unsubscribe(sub)
        finally:
            if loop:
                await asyncio.shield(loop)

    async def click(self, frame, x: int, y: int):
        if (
            not self.frame
            or self.frame.connection_id != frame.connection_id
            or self.frame.size != frame.size
        ):
            raise CoreError("STALE_FRAME")
        return await self.endpoint.click(frame.connection_id, x, y)
