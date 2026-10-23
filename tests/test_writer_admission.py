"""Bounded FIFO turns on real SQLite connections and native executor lifetimes."""
import asyncio
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from pathlib import Path
from queue import Queue
import sqlite3
from threading import Event, Lock
import time

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import event, select

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
from network_monitoring.infrastructure.auth.adapters import StoreAdapter
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.sessions import SessionRepository, SessionStorageError
from network_monitoring.infrastructure.persistence.writer_admission import WriterAdmission, WriterAdmissionError


LABEL = ContextVar('writer_test_label', default=None)


def observe_enqueues(gate):
    arrivals = Queue()
    class ObservedDeque(deque):
        def append(self, ticket):
            super().append(ticket)
            arrivals.put(LABEL.get())
    gate._queue = ObservedDeque(gate._queue)
    return arrivals


@pytest.fixture
def db(tmp_path):
    path = tmp_path/'writers.sqlite'
    cfg = Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    cfg.attributes['database_path'] = path
    command.upgrade(cfg, 'head')
    engine = create_sqlite_engine(path)
    with engine.begin() as connection:
        connection.execute(m.roles.insert().values(id=1, name='Administrator'))
        connection.execute(m.users.insert().values(id=1, username='writer-fixture',
                                                  password_hash='test-only-hash', role_id=1))
    repo = SessionRepository(engine)
    for i in range(6):
        assert repo.insert(f'{i:064x}', 1, 'test-only-hash', 100)
    try:
        yield engine, repo
    finally:
        assert engine._writer_admission.snapshot()['owner'] == 0
        assert engine._writer_admission.snapshot()['waiting'] == 0
        with engine.connect() as connection:
            assert connection.exec_driver_sql('PRAGMA integrity_check').scalar_one() == 'ok'
            assert not connection.exec_driver_sql('PRAGMA foreign_key_check').all()
            assert [connection.exec_driver_sql('PRAGMA '+name).scalar_one() for name in
                    ('journal_mode', 'synchronous', 'foreign_keys', 'busy_timeout')] == ['delete', 2, 1, 5000]
        engine.dispose()


@pytest.mark.parametrize('shared_session', [True, False])
def test_fifo_no_later_bypass_across_real_connections_and_sessions(db, shared_session):
    engine, repo = db
    gate = engine._writer_admission
    held = gate.acquire()
    arrivals = observe_enqueues(gate)
    begins = []
    clock_lock = Lock()
    clock = 100
    def sample():
        nonlocal clock
        with clock_lock:
            clock += 1
            return clock
    def began(connection, cursor, statement, parameters, context, many):
        if statement == 'BEGIN IMMEDIATE':
            begins.append(LABEL.get())
            assert gate.snapshot()['owner'] == 1
    def work(i):
        marker = LABEL.set(i)
        try:
            return repo.touch(f'{0 if shared_session else i:064x}', sample,
                              allowed_roles={'Administrator'})
        finally:
            LABEL.reset(marker)
    event.listen(engine, 'after_cursor_execute', began)
    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = []
            try:
                for i in range(6):
                    futures.append(pool.submit(work, i))
                    assert arrivals.get(timeout=3) == i
                assert begins == [] and gate.snapshot()['waiting'] == 6
                assert not any(future.done() for future in futures)
            finally:
                gate.release(held)
            assert [future.result(timeout=5) for future in futures] == [(1, 'Administrator')]*6
        assert begins == list(range(6))
        assert clock == 106
        if shared_session:
            assert repo.lookup(f'{0:064x}').last_seen_at_us == 106
    finally:
        event.remove(engine, 'after_cursor_execute', began)


def test_capacity_includes_owner_no_extra_backlog_and_recovery():
    gate = WriterAdmission()
    assert gate.CAPACITY == DatabaseExecutor.CAPACITY == 32
    held = gate.acquire()
    arrivals = observe_enqueues(gate)
    def work(i):
        LABEL.set(i)
        ticket = gate.acquire()
        gate.release(ticket)
    with ThreadPoolExecutor(max_workers=31) as pool:
        futures = []
        try:
            for i in range(31):
                futures.append(pool.submit(work, i))
                assert arrivals.get(timeout=3) == i
            assert gate.snapshot()['waiting'] == 31
            with pytest.raises(WriterAdmissionError, match='^writer_admission_unavailable$'):
                gate.acquire()
            assert gate.snapshot()['waiting'] == 31
        finally:
            gate.release(held)
        for future in futures:
            future.result(timeout=5)
    assert gate.snapshot()['owner'] == gate.snapshot()['waiting'] == 0


def test_finite_admission_timeout_removes_waiter_and_preserves_owner(monkeypatch):
    gate = WriterAdmission()
    assert gate.WAIT_TIMEOUT_S == 5.0
    held = gate.acquire()
    monkeypatch.setattr(gate, 'WAIT_TIMEOUT_S', .05)  # Gate only; SQLite remains 5000ms.
    started = time.monotonic()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(gate.acquire)
            with pytest.raises(WriterAdmissionError):
                future.result(timeout=2)
        assert time.monotonic()-started < 2
        assert gate.snapshot()['owner'] == 1 and gate.snapshot()['waiting'] == 0
    finally:
        gate.release(held)
    ticket = gate.acquire()
    gate.release(ticket)


def test_contended_event_loop_call_rejects_instead_of_blocking():
    gate = WriterAdmission()
    held = gate.acquire()
    async def scenario():
        with pytest.raises(WriterAdmissionError):
            gate.acquire()
        assert gate.snapshot()['waiting'] == 0
    try:
        asyncio.run(scenario())
    finally:
        gate.release(held)


def test_gate_overload_maps_to_the_existing_generic_http_failure(db, monkeypatch):
    from network_monitoring.presentation.auth import map_failure
    from network_monitoring.presentation.security import error_response
    engine, _ = db
    gate = engine._writer_admission
    held = gate.acquire()
    monkeypatch.setattr(gate, 'CAPACITY', 1)  # Exercise gate rejection below DB capacity.
    try:
        with pytest.raises(AuthFailure, match='^storage_unavailable$') as failure:
            StoreAdapter(engine).resolve(f'{0:064x}', 101, {'Administrator'})
        error = map_failure(failure.value)
        response = error_response(error, None)  # Generic storage error never clears cookies.
        assert response.status_code == 503
        assert response.body == b'{"detail":"service_unavailable"}'
        assert 'set-cookie' not in response.headers
        assert gate.snapshot()['owner'] == 1 and gate.snapshot()['waiting'] == 0
    finally:
        gate.release(held)


def test_ticket_held_through_native_commit_and_readers_remain_independent(db, monkeypatch):
    engine, repo = db
    gate = engine._writer_admission
    reached = Event()
    release = Event()
    commit = engine.dialect.do_commit
    def held_commit(connection):
        if LABEL.get() == 'owner':
            assert gate.snapshot()['owner'] == 1
            reached.set()
            assert release.wait(5)
        return commit(connection)
    monkeypatch.setattr(engine.dialect, 'do_commit', held_commit)
    def write(label):
        LABEL.set(label)
        return repo.touch(f'{0:064x}', 101, allowed_roles={'Administrator'})
    with ThreadPoolExecutor(max_workers=3) as pool:
        owner = pool.submit(write, 'owner')
        try:
            assert reached.wait(3)
            arrivals = observe_enqueues(gate)
            waiter = pool.submit(write, 'waiter')
            assert arrivals.get(timeout=3) == 'waiter'
            reader = pool.submit(repo.lookup, f'{0:064x}')
            assert reader.result(timeout=2).last_seen_at_us == 100
            assert not owner.done() and not waiter.done()
            assert gate.snapshot()['owner'] == 1 and gate.snapshot()['waiting'] == 1
        finally:
            release.set()
        assert owner.result(timeout=5) == waiter.result(timeout=5) == (1, 'Administrator')


@pytest.mark.parametrize('failure_stage', ['begin', 'statement', 'commit', 'rollback'])
def test_failures_roll_back_close_and_release_for_next_writer(db, monkeypatch, failure_stage):
    engine, repo = db
    execute, commit, rollback = engine.dialect.do_execute, engine.dialect.do_commit, engine.dialect.do_rollback
    def fail_execute(cursor, statement, parameters, context=None):
        if ((failure_stage == 'begin' and statement == 'BEGIN IMMEDIATE') or
            (failure_stage in {'statement', 'rollback'} and statement.startswith('UPDATE auth_sessions '))):
            raise sqlite3.OperationalError('test-only native failure')
        return execute(cursor, statement, parameters, context)
    def fail_commit(connection):
        raise sqlite3.OperationalError('test-only commit failure')
    def fail_rollback(connection):
        if connection.dbapi_connection._writer_ticket is not None:
            raise sqlite3.OperationalError('test-only rollback failure')
        return rollback(connection)
    with monkeypatch.context() as patch:
        patch.setattr(engine.dialect, 'do_execute', fail_execute)
        if failure_stage == 'commit':patch.setattr(engine.dialect, 'do_commit', fail_commit)
        if failure_stage == 'rollback':patch.setattr(engine.dialect, 'do_rollback', fail_rollback)
        with pytest.raises(SessionStorageError, match='^session_storage_unavailable$'):
            repo.touch(f'{0:064x}', 101, allowed_roles={'Administrator'})
    assert engine._writer_admission.snapshot()['owner'] == 0
    assert repo.lookup(f'{0:064x}').last_seen_at_us == 100
    assert repo.touch(f'{0:064x}', 102, allowed_roles={'Administrator'}) == (1, 'Administrator')


def test_connection_invalidation_releases_only_after_native_close(db):
    engine, repo = db
    connection = engine.connect().execution_options(sqlite_begin_immediate=True)
    transaction = connection.begin()
    connection.execute(m.auth_sessions.update().values(last_seen_at_us=101))
    assert engine._writer_admission.snapshot()['owner'] == 1
    connection.invalidate()
    connection.close()
    assert engine._writer_admission.snapshot()['owner'] == 0
    assert repo.lookup(f'{0:064x}').last_seen_at_us == 100


def test_failed_owner_cannot_strand_a_queued_writer(db, monkeypatch):
    engine, repo = db
    entered, release = Event(), Event()
    execute = engine.dialect.do_execute
    def fail_owner(cursor, statement, parameters, context=None):
        if LABEL.get() == 'bad' and statement.startswith('UPDATE auth_sessions '):
            entered.set()
            assert release.wait(5)
            raise sqlite3.OperationalError('test-only owner failure')
        return execute(cursor, statement, parameters, context)
    monkeypatch.setattr(engine.dialect, 'do_execute', fail_owner)
    def work(label):
        LABEL.set(label)
        return repo.touch(f'{0:064x}', 101, allowed_roles={'Administrator'})
    with ThreadPoolExecutor(max_workers=2) as pool:
        bad = pool.submit(work, 'bad')
        try:
            assert entered.wait(3)
            arrivals = observe_enqueues(engine._writer_admission)
            good = pool.submit(work, 'good')
            assert arrivals.get(timeout=3) == 'good'
        finally:
            release.set()
        with pytest.raises(SessionStorageError):bad.result(timeout=5)
        assert good.result(timeout=5) == (1, 'Administrator')


@pytest.mark.parametrize('cancel_stage', ['waiting', 'executing'])
def test_cancelled_caller_retains_native_slot_and_shutdown_drains_turn(db, monkeypatch, cancel_stage):
    engine, repo = db
    gate = engine._writer_admission
    executor = DatabaseExecutor()
    reached, release = Event(), Event()
    commit = engine.dialect.do_commit
    held = gate.acquire() if cancel_stage == 'waiting' else None
    arrivals = observe_enqueues(gate)
    def held_commit(connection):
        if cancel_stage == 'executing':
            reached.set()
            assert release.wait(5)
        return commit(connection)
    monkeypatch.setattr(engine.dialect, 'do_commit', held_commit)
    async def scenario():
        nonlocal held
        job = asyncio.create_task(executor.run(repo.touch, f'{0:064x}', 101,
                                               allowed_roles={'Administrator'}))
        closing = None
        try:
            if cancel_stage == 'waiting':
                await asyncio.wait_for(asyncio.to_thread(arrivals.get, True, 3), 4)
                assert gate.snapshot()['waiting'] == 1
            else:
                assert await asyncio.to_thread(reached.wait, 3)
                assert gate.snapshot()['owner'] == 1
            job.cancel()
            with pytest.raises(asyncio.CancelledError):await job
            assert executor._active == 1
            closing = asyncio.create_task(executor.aclose())
            await asyncio.sleep(0)
            assert executor._closed and not closing.done()
            with pytest.raises(AuthFailure, match='^storage_unavailable$'):
                await executor.run(lambda: None)
        finally:
            if held is not None:gate.release(held);held = None
            release.set()
            if closing is not None:await closing
            else:await executor.aclose()
            await asyncio.gather(job, return_exceptions=True)
        assert executor._active == 0
        assert all(not thread.is_alive() for thread in executor._executor._threads)
    try:
        asyncio.run(scenario())
    finally:
        if held is not None:gate.release(held)
        release.set()
    monkeypatch.setattr(engine.dialect, 'do_commit', commit)
    assert repo.lookup(f'{0:064x}').last_seen_at_us == 101
    assert gate.snapshot()['owner'] == gate.snapshot()['waiting'] == 0
