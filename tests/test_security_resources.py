"""Deterministic admission, concurrent reservation and native-job cancellation."""

import asyncio
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

import pytest

from network_monitoring.application.login_admission import LoginAdmission
from network_monitoring.infrastructure.security.hash_executor import (
    HashExecutor, HashCapacityError, HashExecutionError,
)


class Clock:
    now = 0

    def __call__(self):
        return self.now


def admission(clock):
    return LoginAdmission(bytes(range(32)), clock=clock)


@pytest.mark.parametrize("username", ["known", "unknown", " Unicode 密 ! "])
def test_username_windows_identical_and_blocked_requests_do_not_extend(username):
    clock = Clock()
    limiter = admission(clock)
    assert all(limiter.credentials("127.0.0.1", username).allowed for _ in range(5))
    assert limiter.credentials("127.0.0.2", username).retry_after == 900
    clock.now = 899.1
    assert limiter.credentials("127.0.0.1", username).retry_after == 1
    clock.now = 900
    assert limiter.credentials("127.0.0.1", username).allowed
    assert username not in repr(limiter._credentials._users)


def test_credential_source_limit_counts_successes_and_invalid_input():
    limiter = admission(Clock())
    assert all(limiter.credentials("::1").allowed for _ in range(20))
    assert limiter.credentials("::1", "different").code == "rate_limited"
    assert limiter.credentials("::2", "different").allowed


def test_credential_global_limit_and_exact_boundary():
    clock = Clock()
    limiter = admission(clock)
    assert all(limiter.credentials(f"10.0.0.{i}", f"user{i}").allowed for i in range(1, 61))
    assert limiter.credentials("10.0.0.99", "unknown").retry_after == 60
    clock.now = 60
    assert limiter.credentials("10.0.0.99", "unknown").allowed


def test_context_budgets_separate_and_no_username_work():
    limiter = admission(Clock())
    assert all(limiter.context("127.0.0.1").allowed for _ in range(30))
    assert not limiter.context("127.0.0.1").allowed
    assert limiter.credentials("127.0.0.1", "unknown").allowed
    assert all(limiter.credentials("127.0.0.2").allowed for _ in range(20))
    assert not limiter.credentials("127.0.0.2").allowed
    assert limiter.context("127.0.0.2").allowed
    assert not limiter._contexts._users


def test_context_global_boundary_and_flood_bound():
    clock = Clock()
    limiter = admission(clock)
    for i in range(1, 301):
        assert limiter.context(f"10.0.{i//256}.{i%256}").allowed
    for i in range(1, 3000):
        assert not limiter.context(f"10.1.{i//256}.{i%256}").allowed
    assert len(limiter._contexts._sources) == 300
    assert len(limiter._contexts._global) == 300
    clock.now = 60
    assert limiter.context("::1").allowed
    assert len(limiter._contexts._sources) == 1


@pytest.mark.parametrize("context", [False, True])
def test_map_capacity_fails_closed_without_eviction(context):
    limiter = admission(Clock())
    window = limiter._contexts if context else limiter._credentials
    # Defensive capacity guard is unreachable under today's stricter global
    # windows; inject occupancy to verify that the guard cannot evict live keys.
    window._sources = {f"key{i}": deque([0]) for i in range(1024)}
    result = limiter.context("::1") if context else limiter.credentials("::1")
    assert result.code == "limiter_saturated" and result.retry_after == 60
    assert len(window._sources) == 1024 and not window._global


def test_username_map_capacity_guard():
    limiter = admission(Clock())
    limiter._credentials._users = {bytes(str(i), "ascii"): deque([0]) for i in range(1024)}
    assert limiter.credentials("::1", "new-user").code == "limiter_saturated"
    assert not limiter._credentials._sources


def test_atomic_concurrent_admission():
    limiter = admission(Clock())
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda _: limiter.credentials("::1", "same"), range(64)))
    assert sum(r.allowed for r in results) == 5
    assert len(limiter._credentials._global) == 5


def test_secret_and_peer_validation():
    with pytest.raises(ValueError, match="invalid_admission_secret"):
        LoginAdmission(b"short")
    with pytest.raises(ValueError, match="^invalid_peer_address$"):
        admission(Clock()).context("attacker string")


def test_cancellation_keeps_both_capacity_slots_until_native_completion():
    async def scenario():
        executor = HashExecutor()
        release = Event()
        started = [Event(), Event()]

        def work(index):
            started[index].set()
            if not release.wait(3):
                raise RuntimeError("test native-job deadline")
            return index

        first = asyncio.create_task(executor.run(work, 0))
        second = asyncio.create_task(executor.run(work, 1))
        try:
            assert await asyncio.to_thread(started[0].wait, 2)
            assert await asyncio.to_thread(started[1].wait, 2)
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            with pytest.raises(HashCapacityError):
                await executor.run(lambda: "must not execute")
            assert executor._active == 2
        finally:
            release.set()
            assert await second == 1
            await executor.aclose()
        assert executor._active == 0
        with pytest.raises(HashCapacityError):
            await executor.run(lambda: 0)
    asyncio.run(scenario())


def test_native_failure_and_submission_failure_release_capacity():
    async def scenario():
        executor = HashExecutor()
        try:
            def fail():
                raise ValueError("sensitive worker exception")
            with pytest.raises(HashExecutionError, match="^hash_execution_failed$"):
                await executor.run(fail)
            assert executor._active == 0
            assert await executor.run(lambda: 42) == 42
            executor._executor.submit = Mock(side_effect=RuntimeError("secret"))
            with pytest.raises(HashExecutionError, match="^hash_submission_failed$"):
                await executor.run(lambda: 0)
            assert executor._active == 0
        finally:
            await executor.aclose()
    asyncio.run(scenario())


def test_shutdown_waits_for_cancelled_native_job_and_rejects_new_jobs():
    async def scenario():
        executor = HashExecutor()
        started, release = Event(), Event()

        def work():
            started.set()
            assert release.wait(3)
            raise ValueError("late sensitive failure after cancellation")

        task = asyncio.create_task(executor.run(work))
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        closing = asyncio.create_task(executor.aclose())
        try:
            # Wait for the public close operation to enter its native wait.
            for _ in range(100):
                if executor._closed:
                    break
                await asyncio.sleep(0)
            assert executor._closed and not closing.done()
            with pytest.raises(HashCapacityError):
                await executor.run(lambda: 0)
        finally:
            release.set()
            await closing
        assert executor._active == 0
    asyncio.run(scenario())


def test_capacity_rejection_does_not_refund_credential_reservation():
    async def scenario():
        limiter = admission(Clock())
        executor = HashExecutor()
        release = Event()
        started = [Event(), Event()]

        def work(i):
            started[i].set()
            assert release.wait(3)

        jobs = [asyncio.create_task(executor.run(work, i)) for i in range(2)]
        try:
            for signal in started:
                assert await asyncio.to_thread(signal.wait, 2)
            for _ in range(5):
                assert limiter.credentials("::1", "unknown").allowed
                with pytest.raises(HashCapacityError):
                    await executor.run(lambda: 0)
            assert not limiter.credentials("::1", "unknown").allowed
        finally:
            release.set()
            await asyncio.gather(*jobs)
            await executor.aclose()
    asyncio.run(scenario())
