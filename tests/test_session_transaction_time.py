"""Transaction-time resolution on real disposable DELETE/FULL SQLite files."""
import asyncio
from contextvars import ContextVar
from dataclasses import asdict
import sqlite3
from threading import Event, Lock

import pytest
from sqlalchemy import event, select

from network_monitoring.application.auth import Authentication
from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.domain.permissions import Capability, Principal
from network_monitoring.infrastructure.auth.adapters import StoreAdapter
from network_monitoring.infrastructure.auth.crypto import CryptoProofs
from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.sessions import ABSOLUTE_US, IDLE_US


REQUEST = ContextVar('transaction_time_test_request', default=None)
START = 1_000_000


class Clock:
    def __init__(self):
        self.now = START
        self.calls = []
        self.advance = False
        self.check = lambda: None
        self.lock = Lock()

    def __call__(self):
        with self.lock:
            self.check()
            if self.advance:
                self.now += 1
            self.calls.append((REQUEST.get(), self.now))
            return self.now


@pytest.fixture
def env(tmp_path):
    engine = create_sqlite_engine(tmp_path / 'transaction-time.sqlite')
    m.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(m.roles.insert(), [
            dict(id=1, name='Administrator'), dict(id=2, name='Viewer')])
        connection.execute(m.users.insert().values(
            id=1, username='transaction-fixture', password_hash='test-only-hash',
            role_id=1, enabled=True))
    store = StoreAdapter(engine)
    proofs = CryptoProofs(bytes(range(32)))
    material = proofs.new_session()
    digest = proofs.digest(material.token)
    assert store.insert(digest, 1, 'test-only-hash', START)
    clock = Clock()
    executor = DatabaseExecutor()
    service = Authentication(store, None, None, proofs, clock=clock,
                             db_work=executor.run)
    try:
        yield service, engine, clock, executor, material.token, digest
    finally:
        asyncio.run(executor.aclose())
        assert executor._active == 0
        with engine.connect() as connection:
            assert connection.exec_driver_sql('PRAGMA integrity_check').scalar() == 'ok'
            assert connection.exec_driver_sql('PRAGMA foreign_key_check').all() == []
            assert [connection.exec_driver_sql('PRAGMA ' + name).scalar() for name in
                    ('journal_mode', 'synchronous', 'foreign_keys', 'busy_timeout')] == [
                        'delete', 2, 1, 5000]
        engine.dispose()


def test_reverse_request_and_writer_order_samples_once_after_real_begin(env, monkeypatch):
    service, engine, clock, _, token, digest = env
    first_entered = Event()
    release_first = Event()
    entries, reservations = [], []
    before = asdict(service.store.sessions.lookup(digest))

    acquire = engine._writer_admission.acquire
    def before_admission():
        # Request entry can precede ticket enqueue. Once queued, the new gate
        # intentionally forbids the old before-SQL writer overtaking scenario.
        label = REQUEST.get()
        entries.append(label)
        if label == 'first':
            first_entered.set()
            assert release_first.wait(5), 'first writer test deadline'
        return acquire()
    monkeypatch.setattr(engine._writer_admission, 'acquire', before_admission)

    def after_begin(connection, cursor, statement, parameters, context, many):
        if statement == 'BEGIN IMMEDIATE':
            reservations.append(REQUEST.get())

    def after_reservation():
        assert REQUEST.get() in reservations, 'time sampled before writer reservation'

    clock.advance = True
    clock.check = after_reservation
    event.listen(engine, 'after_cursor_execute', after_begin)

    async def resolve(label):
        marker = REQUEST.set(label)
        try:
            return await service.resolve(token)
        finally:
            REQUEST.reset(marker)

    async def scenario():
        first = asyncio.create_task(resolve('first'))
        second = None
        try:
            assert await asyncio.to_thread(first_entered.wait, 5)
            second = asyncio.create_task(resolve('second'))
            assert await asyncio.wait_for(second, 5) == Principal(1, 'Administrator')
            assert not first.done()
            release_first.set()
            assert await asyncio.wait_for(first, 5) == Principal(1, 'Administrator')
        finally:
            release_first.set()
            await asyncio.gather(first, *([second] if second is not None else []),
                                 return_exceptions=True)

    try:
        asyncio.run(scenario())
    finally:
        release_first.set()
        event.remove(engine, 'after_cursor_execute', after_begin)
    assert entries == ['first', 'second']
    assert reservations == ['second', 'first']
    assert clock.calls == [('second', START + 1), ('first', START + 2)]
    after = asdict(service.store.sessions.lookup(digest))
    assert after == before | {'last_seen_at_us': START + 2}


@pytest.mark.parametrize('last_seen,now,code', [
    (START, START - 1, 'invalid_clock'),
    (START + 2, START + 1, 'invalid_clock'),
    (START, START + IDLE_US, 'unauthenticated'),
    (START + ABSOLUTE_US - 1, START + ABSOLUTE_US, 'unauthenticated'),
])
def test_transaction_time_preserves_rollback_and_exact_expiry(env, last_seen, now, code):
    service, engine, clock, _, token, digest = env
    with engine.begin() as connection:
        connection.execute(m.auth_sessions.update().values(last_seen_at_us=last_seen))
    before = asdict(service.store.sessions.lookup(digest))
    clock.now = now
    with pytest.raises(AuthFailure, match='^' + code + '$'):
        asyncio.run(service.resolve(token))
    assert clock.calls == [(None, now)]
    assert asdict(service.store.sessions.lookup(digest)) == before


@pytest.mark.parametrize('boundary', ['idle', 'absolute'])
def test_expiry_reached_while_waiting_for_writer_is_evaluated_after_lock(env, boundary, monkeypatch):
    service, engine, clock, _, token, digest = env
    expires = START + (IDLE_US if boundary == 'idle' else ABSOLUTE_US)
    if boundary == 'absolute':
        # Isolate absolute expiry from idle expiry at the evaluation boundary.
        with engine.begin() as connection:
            connection.execute(m.auth_sessions.update().values(last_seen_at_us=expires - 1))
    before = asdict(service.store.sessions.lookup(digest))
    clock.now = expires - 1
    waiting_for_writer = Event()

    acquire = engine._writer_admission.acquire
    def before_admission():
        if REQUEST.get() == 'waiting-expiry':
            waiting_for_writer.set()
        return acquire()
    monkeypatch.setattr(engine._writer_admission, 'acquire', before_admission)

    async def resolve():
        marker = REQUEST.set('waiting-expiry')
        try:
            return await service.resolve(token)
        finally:
            REQUEST.reset(marker)

    async def scenario():
        # This separate real connection owns the writer reservation before the
        # request arrives. The request cannot evaluate until it is released.
        with engine.connect() as holder:
            reservation = holder.execution_options(sqlite_begin_immediate=True).begin()
            task = asyncio.create_task(resolve())
            try:
                assert await asyncio.to_thread(waiting_for_writer.wait, 5)
                with clock.lock:
                    assert clock.calls == []
                    clock.now = expires
                assert not task.done()
                reservation.rollback()
                with pytest.raises(AuthFailure, match='^unauthenticated$'):
                    await asyncio.wait_for(task, 5)
            finally:
                if reservation.is_active:
                    reservation.rollback()
                await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    assert clock.calls == [('waiting-expiry', expires)]
    assert asdict(service.store.sessions.lookup(digest)) == before


def test_equal_last_seen_is_valid_and_immutable_fields_are_preserved(env):
    service, _, clock, _, token, digest = env
    before = asdict(service.store.sessions.lookup(digest))

    async def scenario():
        assert await service.resolve(token) == Principal(1, 'Administrator')
        assert await service.resolve(token) == Principal(1, 'Administrator')

    asyncio.run(scenario())
    assert clock.calls == [(None, START), (None, START)]
    assert asdict(service.store.sessions.lookup(digest)) == before


@pytest.mark.parametrize('change,code', [
    ('disabled', 'unauthenticated'),
    ('viewer', 'access_denied'),
    ('revoked', 'unauthenticated'),
])
def test_transaction_time_rechecks_enabled_role_and_revocation(env, change, code):
    service, engine, clock, _, token, digest = env
    with engine.begin() as connection:
        if change == 'disabled':
            connection.execute(m.users.update().values(enabled=False))
        elif change == 'viewer':
            connection.execute(m.users.update().values(role_id=2))
        else:
            connection.execute(m.auth_sessions.update().values(revoked_at_us=START))
    before = asdict(service.store.sessions.lookup(digest))
    clock.now += 1
    with pytest.raises(AuthFailure, match='^' + code + '$'):
        asyncio.run(service.resolve(token, Capability.MANAGE_BUSINESS))
    assert clock.calls == [(None, START + 1)]
    assert asdict(service.store.sessions.lookup(digest)) == before


def test_failure_diagnosis_uses_one_transaction_sample(env, monkeypatch):
    service, engine, clock, _, token, _ = env
    with engine.begin() as connection:
        connection.execute(m.users.update().values(role_id=2))
    original = service.store.sessions.lookup

    def delayed_lookup(*args, **kwargs):
        # Advancing time between the failed touch and its denial-only diagnosis
        # must not replace the evaluation sample with an unrelated expiry time.
        clock.now = START + ABSOLUTE_US
        return original(*args, **kwargs)

    monkeypatch.setattr(service.store.sessions, 'lookup', delayed_lookup)
    clock.now += 1
    with pytest.raises(AuthFailure, match='^access_denied$'):
        asyncio.run(service.resolve(token, Capability.MANAGE_BUSINESS))
    assert clock.calls == [(None, START + 1)]


def test_authorization_result_waits_for_successful_commit(env, monkeypatch):
    service, engine, clock, _, token, digest = env
    reached_commit = Event()
    release_commit = Event()
    original = engine.dialect.do_commit

    def delayed_commit(connection):
        reached_commit.set()
        assert release_commit.wait(5), 'commit test deadline'
        original(connection)

    monkeypatch.setattr(engine.dialect, 'do_commit', delayed_commit)
    clock.now += 1

    async def scenario():
        task = asyncio.create_task(service.resolve(token))
        try:
            assert await asyncio.to_thread(reached_commit.wait, 5)
            assert not task.done()
            # A separate reader sees the previously committed value while the
            # authentication result remains withheld by the pending commit.
            with engine.connect() as connection:
                assert connection.scalar(select(m.auth_sessions.c.last_seen_at_us)) == START
            release_commit.set()
            assert await asyncio.wait_for(task, 5) == Principal(1, 'Administrator')
        finally:
            release_commit.set()
            await asyncio.gather(task, return_exceptions=True)

    try:
        asyncio.run(scenario())
    finally:
        release_commit.set()
        monkeypatch.setattr(engine.dialect, 'do_commit', original)
    assert clock.calls == [(None, START + 1)]
    assert service.store.sessions.lookup(digest).last_seen_at_us == START + 1


@pytest.mark.parametrize('where', ['statement', 'commit'])
def test_database_failure_grants_no_principal_and_is_generic(env, monkeypatch, caplog, where):
    service, engine, clock, _, token, digest = env
    before = asdict(service.store.sessions.lookup(digest))
    private_detail = 'private diagnostic-only driver detail'
    original = engine.dialect.do_execute if where == 'statement' else engine.dialect.do_commit

    def failure(*args, **kwargs):
        if where == 'statement' and not str(args[1]).startswith('UPDATE auth_sessions'):
            return original(*args, **kwargs)
        raise sqlite3.OperationalError(private_detail)

    method = 'do_execute' if where == 'statement' else 'do_commit'
    monkeypatch.setattr(engine.dialect, method, failure)
    clock.now += 1
    try:
        with pytest.raises(AuthFailure, match='^storage_unavailable$') as result:
            asyncio.run(service.resolve(token))
    finally:
        monkeypatch.setattr(engine.dialect, method, original)
    assert clock.calls == [(None, START + 1)]
    assert asdict(service.store.sessions.lookup(digest)) == before
    assert private_detail not in str(result.value) + caplog.text
    assert token not in caplog.text


def test_explicit_p3_time_is_validated_and_does_not_read_injected_clock(env):
    service, _, clock, _, token, digest = env

    async def scenario():
        assert await service.resolve(token, now=START + 1) == Principal(1, 'Administrator')
        for invalid in (-1, True, 1.5, 2**63):
            with pytest.raises(AuthFailure, match='^invalid_clock$'):
                await service.resolve(token, now=invalid)

    asyncio.run(scenario())
    assert clock.calls == []
    assert service.store.sessions.lookup(digest).last_seen_at_us == START + 1


@pytest.mark.parametrize('invalid', [-1, True, 1.5, 2**63])
def test_transaction_clock_invalid_value_still_fails_closed(env, invalid):
    service, _, clock, _, token, digest = env
    before = asdict(service.store.sessions.lookup(digest))
    clock.now = invalid
    with pytest.raises(AuthFailure, match='^invalid_clock$'):
        asyncio.run(service.resolve(token))
    assert clock.calls == [(None, invalid)]
    assert asdict(service.store.sessions.lookup(digest)) == before
