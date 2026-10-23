"""Two native hashing jobs, no pending queue; cancellation retains capacity."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Lock


class HashCapacityError(RuntimeError):
    pass


class HashExecutionError(RuntimeError):
    pass


class HashExecutor:
    def __init__(self):
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="nm-argon2")
        self._lock = Lock()
        self._active = 0
        self._closed = False

    async def run(self, operation, /, *args, **kwargs):
        loop = asyncio.get_running_loop()
        with self._lock:
            if self._closed or self._active >= 2:
                raise HashCapacityError("hash_capacity_unavailable")
            self._active += 1
            try:
                future = self._executor.submit(operation, *args, **kwargs)
            except Exception:
                self._active -= 1
                raise HashExecutionError("hash_submission_failed") from None
        future.add_done_callback(self._release)
        # Never cancel the native future when the awaiting request disappears.
        # The callback consumes completion, even if the asyncio wrapper is gone.
        wrapped = asyncio.wrap_future(future, loop=loop)
        wrapped.add_done_callback(self._consume)
        try:
            return await asyncio.shield(wrapped)
        except asyncio.CancelledError:
            raise
        except Exception:
            raise HashExecutionError("hash_execution_failed") from None

    def _release(self, future):
        with self._lock:
            self._active -= 1

    @staticmethod
    def _consume(future):
        if not future.cancelled():
            future.exception()

    async def aclose(self):
        with self._lock:
            self._closed = True
        # Shutdown waits for admitted native work; never block the event loop.
        await asyncio.to_thread(self._executor.shutdown, wait=True, cancel_futures=False)
