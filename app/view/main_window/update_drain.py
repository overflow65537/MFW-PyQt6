"""Temporary adapter while P6 moves updater ownership from the pages to Desktop."""

import asyncio


class UpdateDrain:
    def __init__(self, *pages):
        self.pages = tuple(p for p in pages if p is not None)
        self.workers = ()

    def begin_shutdown(self):
        # Suspend *all* consumers before stop() can synchronously emit status 0.
        self.workers = tuple(
            dict.fromkeys(
                worker
                for page in self.pages
                for worker in page.suspend_updates()
                if worker is not None
            )
        )
        for worker in self.workers:
            if worker.isRunning():
                worker.requestInterruption()
                worker.stop()

    async def close(self):
        while any(not worker.wait(0) for worker in self.workers):
            await asyncio.sleep(0.025)
        self.workers = ()
