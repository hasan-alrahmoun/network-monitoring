"""P4-REV-01 scheduling invariants; synchronization controls native retirement."""
import asyncio
from contextvars import ContextVar
from threading import Event, Lock

import pytest

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor


class HeldJobs:
    def __init__(self, count):
        self.loop = asyncio.get_running_loop()
        self.count = count
        self.started = asyncio.Event()
        self.release = Event()
        self.lock = Lock()
        self.entered = 0

    def work(self):
        with self.lock:
            self.entered += 1
            if self.entered == self.count:
                self.loop.call_soon_threadsafe(self.started.set)
        if not self.release.wait(10):
            raise RuntimeError('test synchronization deadline')
        return 'done'


def test_exact_capacity_rejection_and_recovery():
    async def scenario():
        executor = DatabaseExecutor()
        held = HeldJobs(32)
        jobs = [asyncio.create_task(executor.run(held.work)) for _ in range(32)]
        try:
            await asyncio.wait_for(held.started.wait(), 5)
            assert executor._active == 32 and executor._executor._max_workers == 32
            assert executor._executor._work_queue.qsize() == 0
            # This must return while all 32 jobs are still held.
            for _ in range(128):
                with pytest.raises(AuthFailure) as error:
                    await asyncio.wait_for(executor.run(lambda: pytest.fail('excess job ran')), 1)
                assert error.value.code == 'storage_unavailable'
            assert executor._active == 32 and executor._executor._work_queue.qsize() == 0
            held.release.set()
            assert await asyncio.gather(*jobs) == ['done'] * 32
            assert executor._active == 0
            assert await executor.run(lambda: 'recovered') == 'recovered'
        finally:
            held.release.set()
            await executor.aclose()
        assert executor._active == 0 and executor._closed
        assert all(not thread.is_alive() for thread in executor._executor._threads)
    asyncio.run(scenario())


def test_queued_and_running_jobs_retain_capacity_after_cancellation():
    async def scenario():
        executor = DatabaseExecutor()
        # Deliberately serialize worker startup to exercise transient queued jobs.
        executor._executor._max_workers = 1
        held = HeldJobs(1)
        submitted = asyncio.Event()
        original_submit = executor._executor.submit
        count = 0
        def submit(*args, **kwargs):
            nonlocal count
            future = original_submit(*args, **kwargs)
            count += 1
            if count == 32:
                submitted.set()
            return future
        executor._executor.submit = submit
        jobs = [asyncio.create_task(executor.run(held.work)) for _ in range(32)]
        try:
            await asyncio.wait_for(submitted.wait(), 5)
            await asyncio.wait_for(held.started.wait(), 5)
            assert executor._executor._work_queue.qsize() == 31
            for job in jobs:
                job.cancel()
            result = await asyncio.gather(*jobs, return_exceptions=True)
            assert all(isinstance(item, asyncio.CancelledError) for item in result)
            assert executor._active == 32 and executor._executor._work_queue.qsize() == 31
            for _ in range(64):
                with pytest.raises(AuthFailure):
                    await executor.run(held.work)
            assert count == 32 and executor._executor._work_queue.qsize() == 31
        finally:
            held.release.set()
            await executor.aclose()
        assert held.entered == 32 and executor._active == 0
        assert all(not thread.is_alive() for thread in executor._executor._threads)
    asyncio.run(scenario())


@pytest.mark.parametrize('failure', [False, True])
def test_context_results_failures_and_reservation_reuse(failure, caplog):
    async def scenario():
        executor = DatabaseExecutor()
        marker = ContextVar('db-work-context', default=None)
        marker.set('request context')
        def operation():
            assert marker.get() == 'request context'
            if failure:
                raise RuntimeError('SQL private token must not escape')
            return 42
        try:
            for _ in range(64):
                if failure:
                    with pytest.raises(AuthFailure) as error:
                        await executor.run(operation)
                    assert str(error.value) == 'storage_unavailable'
                else:
                    assert await executor.run(operation) == 42
                assert executor._active == 0
        finally:
            await executor.aclose()
        assert 'SQL private token' not in caplog.text
    asyncio.run(scenario())


def test_submission_failure_releases_once_and_preserves_safe_policy_failure(monkeypatch):
    async def scenario():
        executor = DatabaseExecutor()
        original = executor._executor.submit
        def fail(*args, **kwargs):
            raise RuntimeError('private submit details')
        monkeypatch.setattr(executor._executor, 'submit', fail)
        try:
            with pytest.raises(AuthFailure, match='^storage_unavailable$'):
                await executor.run(lambda: None)
            assert executor._active == 0
            monkeypatch.setattr(executor._executor, 'submit', original)
            expected = AuthFailure('access_denied')
            def denied():
                raise expected
            with pytest.raises(AuthFailure) as error:
                await executor.run(denied)
            assert error.value is expected
            assert await executor.run(lambda: 1) == 1
            assert executor._active == 0
        finally:
            monkeypatch.setattr(executor._executor, 'submit', original)
            await executor.aclose()
    asyncio.run(scenario())


def test_cancelled_shutdown_drains_once_and_rejects_new_work(monkeypatch):
    async def scenario():
        executor = DatabaseExecutor()
        held = HeldJobs(1)
        joining = asyncio.Event()
        loop = asyncio.get_running_loop()
        original = executor._executor.shutdown
        joins = 0
        def shutdown(*args, **kwargs):
            nonlocal joins
            joins += 1
            loop.call_soon_threadsafe(joining.set)
            return original(*args, **kwargs)
        monkeypatch.setattr(executor._executor, 'shutdown', shutdown)
        job = asyncio.create_task(executor.run(held.work))
        await asyncio.wait_for(held.started.wait(), 5)
        first = asyncio.create_task(executor.aclose())
        second = asyncio.create_task(executor.aclose())
        try:
            await asyncio.wait_for(joining.wait(), 5)
            assert executor._closed and executor._active == 1
            with pytest.raises(AuthFailure):
                await executor.run(lambda: pytest.fail('post-close submission ran'))
            first.cancel()
            # A loop turn delivers cancellation; it must not finish the close.
            await asyncio.sleep(0)
            first.cancel()
            await asyncio.sleep(0)
            assert not first.done() and not second.done() and executor._active == 1
        finally:
            held.release.set()
        assert await job == 'done'
        results = await asyncio.gather(first, second, return_exceptions=True)
        assert isinstance(results[0], asyncio.CancelledError) and results[1] is None
        assert joins == 1 and executor._active == 0
        assert all(not thread.is_alive() for thread in executor._executor._threads)
    asyncio.run(scenario())


def test_cancelled_job_exception_is_consumed():
    async def scenario():
        executor = DatabaseExecutor()
        held = HeldJobs(1)
        loop = asyncio.get_running_loop()
        errors = []
        loop.set_exception_handler(lambda loop, context: errors.append(context))
        def failure():
            held.work()
            raise RuntimeError('private abandoned SQL diagnostics')
        job = asyncio.create_task(executor.run(failure))
        try:
            await asyncio.wait_for(held.started.wait(), 5)
            job.cancel()
            with pytest.raises(asyncio.CancelledError):
                await job
            assert executor._active == 1
        finally:
            held.release.set()
            await executor.aclose()
        assert executor._active == 0
        assert not errors
    asyncio.run(scenario())


def test_hash_allocation_failure_closes_allocated_database_executor(monkeypatch):
    from network_monitoring.infrastructure.auth import runtime
    instances=[]
    class Tracked(DatabaseExecutor):
        def __init__(self):
            super().__init__();instances.append(self)
    def failure():
        raise RuntimeError('injected allocation failure')
    monkeypatch.setattr(runtime,'DatabaseExecutor',Tracked)
    monkeypatch.setattr(runtime,'HashExecutor',failure)
    async def scenario():
        with pytest.raises(RuntimeError,match='injected allocation failure'):
            await runtime.build_runtime(None,None)
        assert len(instances)==1 and instances[0]._closed and instances[0]._active==0
    asyncio.run(scenario())
