"""Host-owned capacity. Blocking native waits never occupy stop workers."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import threading

from app.core.model import CoreError
from app.core.runner.maafw import MaaFW


async def finish_before_cancel(awaitable, *, on_cancel=None):
    """Keep ownership until the protected operation returns, even on repeated cancel()."""
    task = asyncio.ensure_future(awaitable)
    cancelled = None
    while not task.done():
        try:
            # wait() leaves the child running and lets us inspect its outcome
            # after a concurrent cancellation, including late native errors.
            await asyncio.wait((task,))
        except asyncio.CancelledError as exc:
            if cancelled is None:
                cancelled = exc
                if on_cancel is not None and not task.done():
                    on_cancel()
    if cancelled is not None and not task.cancelled():
        raise cancelled from task.exception()
    return task.result()


class ExecutionPools:
    """Create once per host event loop. Close after all its Cores have closed."""

    def __init__(self, parallelism: int = 8):
        self._tasks = ThreadPoolExecutor(parallelism, thread_name_prefix="mfw-task")
        self._control = ThreadPoolExecutor(2, thread_name_prefix="mfw-stop")
        self._available = asyncio.Semaphore(parallelism)

    async def submit(
        self, native: MaaFW, entry: str, override: dict, stop: asyncio.Event
    ):
        # Don't queue long, uncancellable jobs inside ThreadPoolExecutor.
        acquire = asyncio.create_task(self._available.acquire())
        cancelled = asyncio.create_task(stop.wait())
        try:
            await asyncio.wait(
                (acquire, cancelled), return_when=asyncio.FIRST_COMPLETED
            )
            if stop.is_set():
                raise CoreError("CANCELLED")
            return await asyncio.get_running_loop().run_in_executor(
                self._tasks, native.run_task, entry, override
            )
        finally:
            cancelled.cancel()
            if acquire.done() and not acquire.cancelled():
                self._available.release()
            else:
                acquire.cancel()

    def stop(self, native: MaaFW) -> asyncio.Future:
        return asyncio.get_running_loop().run_in_executor(
            self._control, native.request_stop
        )

    def close(self):
        self._tasks.shutdown(wait=True)
        self._control.shutdown(wait=True)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class Cancellation:
    """Each flag has one audience. Only the loop sets them."""

    def __init__(self):
        self.native = threading.Event()
        self.requested = asyncio.Event()

    def request(self) -> None:
        self.native.set()
        self.requested.set()

    def check(self) -> None:
        if self.requested.is_set():
            raise CoreError("CANCELLED")

    async def sleep(self, seconds: float) -> bool:
        try:
            await asyncio.wait_for(self.requested.wait(), timeout=seconds)
        except TimeoutError:
            pass
        return not self.requested.is_set()
