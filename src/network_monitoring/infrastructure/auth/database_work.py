"""Lifespan-owned DB offload: 32 outstanding jobs, nonblocking admission.

Native futures are private and never cancelled. A cancelled caller retains its
slot until the callable returns, including any transient executor queue residence.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from functools import partial
from threading import Lock

from network_monitoring.application.auth_ports import AuthFailure


class DatabaseExecutor:
    # Approved P4-REV-01 bound; matches section 3.1's DB execution capacity.
    CAPACITY = 32

    def __init__(self):
        self._executor = ThreadPoolExecutor(max_workers=self.CAPACITY, thread_name_prefix='nm-auth-db')
        self._lock = Lock()
        self._active = 0
        self._closed = False
        self._shutdown_future = None

    async def run(self, operation, /, *args, **kwargs):
        loop = asyncio.get_running_loop()
        context = copy_context()
        with self._lock:
            if self._closed or self._active >= self.CAPACITY:
                raise AuthFailure('storage_unavailable')
            self._active += 1
            try:
                native = self._executor.submit(context.run, operation, *args, **kwargs)
            except Exception:
                self._active -= 1
                raise AuthFailure('storage_unavailable') from None
        native.add_done_callback(self._release)
        wrapped = asyncio.wrap_future(native, loop=loop)
        waiting = loop.create_future()
        # Separate caller cancellation from native lifetime. Unlike shield(),
        # this bridge consumes abandoned exceptions without reporting them to
        # the loop's exception handler (which could log private SQL arguments).
        wrapped.add_done_callback(partial(self._complete, waiting=waiting))
        try:
            return await waiting
        except asyncio.CancelledError:
            raise
        except AuthFailure:
            raise
        except Exception:
            raise AuthFailure('storage_unavailable') from None

    def _release(self, native):
        with self._lock:
            self._active -= 1

    @staticmethod
    def _complete(future, *, waiting):
        if future.cancelled():
            if not waiting.done():
                waiting.cancel()
            return
        error = future.exception()
        if not waiting.done():
            if error is None:
                waiting.set_result(future.result())
            else:
                waiting.set_exception(error)

    async def aclose(self):
        # No await between closing admission and scheduling the join. The service
        # and its shutdown task belong to the application's one lifespan loop.
        with self._lock:
            self._closed = True
        if self._shutdown_future is None:
            # Join from the separate default executor, never from this DB pool.
            self._shutdown_future = asyncio.get_running_loop().run_in_executor(
                None, partial(self._executor.shutdown, wait=True, cancel_futures=False))
        cancelled = False
        while True:
            try:
                await asyncio.shield(self._shutdown_future)
                break
            except asyncio.CancelledError:
                # Do not let lifespan cancellation dispose the engine before
                # native drainage. Repeated cancellation still waits for join.
                cancelled = True
        if cancelled:
            raise asyncio.CancelledError
