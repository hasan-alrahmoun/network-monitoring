"""P2 storage acceptance on disposable DELETE databases, both schema paths."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
import sqlite3

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import event, inspect, select
from sqlalchemy.exc import IntegrityError

from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.sessions import (
    SessionRepository, SessionStorageError, SessionCapacityError,
    ABSOLUTE_US, IDLE_US, MAX_CREATED_US,
)


def cfg(path):
    config = Config(str(Path(__file__).resolve().parents[1] / 'alembic.ini'))
    config.attributes['database_path'] = path
    return config


def digest(n=0):
    return f'{n:064x}'


def row(n=0, **changes):
    return dict(token_digest=digest(n), user_id=1, created_at_us=100,
                last_seen_at_us=100, absolute_expires_at_us=100+ABSOLUTE_US,
                revoked_at_us=None) | changes


@pytest.fixture(params=['metadata', 'migration'])
def db(tmp_path, request):
    path = tmp_path / 'sessions.sqlite'
    if request.param == 'migration':
        command.upgrade(cfg(path), 'head')
    engine = create_sqlite_engine(path)
    try:
        if request.param == 'metadata':
            m.metadata.create_all(engine)
        with engine.begin() as c:
            c.execute(m.roles.insert(), [dict(id=1, name='Administrator'), dict(id=2, name='Viewer')])
            c.execute(m.users.insert(), [dict(id=1, username='admin', password_hash='test-hash', role_id=1),
                                       dict(id=2, username='viewer', password_hash='test-hash', role_id=2)])
        yield engine, SessionRepository(engine)
        with engine.connect() as c:
            assert c.exec_driver_sql('PRAGMA integrity_check').scalar() == 'ok'
            assert c.exec_driver_sql('PRAGMA foreign_key_check').all() == []
            assert [c.exec_driver_sql(f'PRAGMA {p}').scalar() for p in
                    ('journal_mode', 'synchronous', 'foreign_keys', 'busy_timeout')] == ['delete', 2, 1, 5000]
    finally:
        engine.dispose()


INVALID = [
    ('token_digest', None), ('token_digest', 'a'*63), ('token_digest', 'a'*65),
    ('token_digest', 'A'*64), ('token_digest', 'g'*64), ('token_digest', b'a'*64),
    ('token_digest', 'a'*64+'\0'), ('token_digest', 'a'*63+'\0'),
    ('user_id', None), ('user_id', 99), ('user_id', 1.5), ('user_id', b'1'),
    ('created_at_us', None), ('created_at_us', -1), ('created_at_us', 0.5),
    ('created_at_us', b'100'), ('created_at_us', 'invalid'),
    ('created_at_us', MAX_CREATED_US+1),
    ('last_seen_at_us', None), ('last_seen_at_us', 99),
    ('last_seen_at_us', 100+ABSOLUTE_US), ('last_seen_at_us', 100.5),
    ('last_seen_at_us', b'100'), ('last_seen_at_us', 'invalid'),
    ('absolute_expires_at_us', None), ('absolute_expires_at_us', 100+ABSOLUTE_US-1),
    ('absolute_expires_at_us', 100+ABSOLUTE_US+1), ('absolute_expires_at_us', 1.5),
    ('absolute_expires_at_us', b'100'), ('absolute_expires_at_us', 'invalid'),
    ('revoked_at_us', 99), ('revoked_at_us', 100.5),
    ('revoked_at_us', b'100'), ('revoked_at_us', 'invalid'),
]


@pytest.mark.parametrize('column,value', INVALID)
def test_constraints(db, column, value):
    engine, _ = db
    values = row(**{column: value})
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.exec_driver_sql('INSERT INTO auth_sessions ('+','.join(values)+') VALUES ('+
                          ','.join('?' for _ in values)+')', tuple(values.values()))


def test_boundary_storage_fk_and_unique(db):
    engine, repo = db
    for n, now in enumerate((0, MAX_CREATED_US)):
        assert repo.insert(digest(n), 1, 'test-hash', now)
        assert asdict(repo.lookup(digest(n))) == dict(token_digest=digest(n), user_id=1,
            created_at_us=now, last_seen_at_us=now, absolute_expires_at_us=now+ABSOLUTE_US, revoked_at_us=None)
    with pytest.raises(SessionStorageError):
        repo.insert(digest(), 1, 'test-hash', 0)
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(m.users.delete().where(m.users.c.id == 1))
    with engine.begin() as c:
        c.execute(m.auth_sessions.update().where(m.auth_sessions.c.token_digest == digest()).values(revoked_at_us=2**63-1))


@pytest.mark.parametrize('changes', [dict(token_digest=digest(8)), dict(user_id=2),
    dict(created_at_us=99, absolute_expires_at_us=99+ABSOLUTE_US),
    dict(absolute_expires_at_us=200+ABSOLUTE_US), dict(last_seen_at_us=99)])
def test_immutable_trigger(db, changes):
    engine, repo = db
    assert repo.insert(digest(), 1, 'test-hash', 100)
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(m.auth_sessions.update().values(**changes))
    assert repo.lookup(digest()).last_seen_at_us == 100


@pytest.mark.parametrize('changes', [dict(revoked_at_us=None), dict(revoked_at_us=102),
                                     dict(last_seen_at_us=101)])
def test_terminal_trigger(db, changes):
    engine, repo = db
    repo.insert(digest(), 1, 'test-hash', 100)
    assert repo.revoke(digest(), 101) == 'revoked'
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(m.auth_sessions.update().values(**changes))
    with engine.begin() as c:
        c.execute(m.auth_sessions.update().values(revoked_at_us=101, last_seen_at_us=100))
    assert repo.revoke(digest(), 999) == 'already_revoked'
    assert repo.lookup(digest()).revoked_at_us == 101


@pytest.mark.parametrize('now,success', [(99, False), (100, True), (100+IDLE_US-1, True),
                                      (100+IDLE_US, False), (100+ABSOLUTE_US, False)])
def test_conditional_touch_boundaries(db, now, success):
    _, repo = db
    repo.insert(digest(), 1, 'test-hash', 100)
    assert (repo.touch(digest(), now, allowed_roles={'Administrator'}) is not None) == success
    assert repo.lookup(digest()).last_seen_at_us == (now if success else 100)


def test_absolute_boundary_and_clock_and_roles(db):
    engine, repo = db
    repo.insert(digest(), 1, 'test-hash', 100)
    with engine.begin() as c:
        c.execute(m.auth_sessions.update().values(last_seen_at_us=100+ABSOLUTE_US-1))
    assert repo.touch(digest(), 100+ABSOLUTE_US-1, allowed_roles={'Administrator'}) == (1, 'Administrator')
    assert repo.touch(digest(), 100+ABSOLUTE_US, allowed_roles={'Administrator'}) is None
    assert repo.touch(digest(), 100+ABSOLUTE_US-2, allowed_roles={'Administrator'}) is None
    repo.insert(digest(1), 2, 'test-hash', 100)
    assert repo.touch(digest(1), 101, allowed_roles={'Administrator'}) is None
    assert repo.touch(digest(1), 101, allowed_roles={'Viewer'}) == (2, 'Viewer')
    with engine.begin() as c:
        c.execute(m.users.update().where(m.users.c.id == 2).values(enabled=False))
    assert repo.touch(digest(1), 102, allowed_roles={'Viewer'}) is None
    assert repo.revoke(digest(1), 100+ABSOLUTE_US) == 'revoked'
    assert repo.touch(digest(1), 103, allowed_roles={'Viewer'}) is None


def test_insert_rechecks_and_session_isolation(db):
    engine, repo = db
    assert repo.insert(digest(), 1, 'wrong-hash', 100) is False
    with engine.begin() as c:
        c.execute(m.users.update().where(m.users.c.id == 1).values(enabled=False))
    assert repo.insert(digest(), 1, 'test-hash', 100) is False
    assert repo.insert(digest(), 99, 'test-hash', 100) is False
    assert repo.insert(digest(), 2, 'test-hash', 100)
    assert repo.insert(digest(1), 2, 'test-hash', 100)
    assert repo.revoke(digest(), 99) == 'clock_invalid'
    assert repo.revoke(digest(), 101) == 'revoked'
    assert repo.lookup(digest(1)).revoked_at_us is None
    assert repo.revoke(digest(9), 101) == 'missing'
    assert repo.lookup(digest(9)) is None


def test_cleanup_batch_bounds_and_eligibility(db):
    engine, repo = db
    with engine.begin() as c:
        c.execute(m.auth_sessions.insert(), [row(i, revoked_at_us=101) for i in range(1100)])
        c.execute(m.auth_sessions.insert(), [row(1100), row(1101)])
    assert repo.cleanup(102, batches=1) == 100
    assert repo.cleanup(102) == 1000
    assert repo.lookup(digest(1100)) is not None
    assert repo.cleanup(100+IDLE_US-1) == 0
    assert repo.cleanup(100+IDLE_US) == 2
    assert repo.lookup(digest(1100)) is None
    for batches in (0, 11, True):
        with pytest.raises(ValueError):
            repo.cleanup(100, batches=batches)


def test_capacity_full_cleanup_and_serialized_insertion(db):
    engine, repo = db
    with engine.begin() as c:
        c.execute(m.auth_sessions.insert(), [row(i) for i in range(10000)])
    with pytest.raises(SessionCapacityError):
        repo.insert(digest(10000), 1, 'test-hash', 100)
    with engine.begin() as c:
        c.execute(m.auth_sessions.delete().where(m.auth_sessions.c.token_digest == digest()))
    def attempt(i):
        try:
            return repo.insert(digest(i), 1, 'test-hash', 100)
        except SessionCapacityError:
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(attempt, [10000, 10001])) == 1
    with engine.begin() as c:
        c.execute(m.auth_sessions.update().where(m.auth_sessions.c.token_digest == digest(1)).values(revoked_at_us=101))
    assert repo.insert(digest(10002), 1, 'test-hash', 102)
    assert repo.lookup(digest(1)) is None


def test_concurrent_touch_revocation_and_failure_rollback(db):
    engine, repo = db
    repo.insert(digest(), 1, 'test-hash', 100)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: repo.revoke(digest(), 101), range(2)))
    assert sorted(results) == ['already_revoked', 'revoked']
    assert repo.touch(digest(), 102, allowed_roles={'Administrator'}) is None
    repo.insert(digest(1), 1, 'test-hash', 100)
    # SQLAlchemy event errors do not mimic a DBAPI commit; use a dialect fault.
    original = engine.dialect.do_commit
    def failure(connection):
        raise sqlite3.OperationalError('sensitive injected commit failure')
    engine.dialect.do_commit = failure
    try:
        with pytest.raises(SessionStorageError, match='^session_storage_unavailable$'):
            repo.touch(digest(1), 101, allowed_roles={'Administrator'})
    finally:
        engine.dialect.do_commit = original
    assert repo.lookup(digest(1)).last_seen_at_us == 100
    assert repo.touch(digest(1), 102, allowed_roles={'Administrator'}) == (1, 'Administrator')


def test_contention_surfaces_and_recovers(db):
    engine, repo = db
    repo.insert(digest(), 1, 'test-hash', 100)
    def immediate_failure(connection, record):
        connection.execute('PRAGMA busy_timeout=0')
    event.listen(engine, 'connect', immediate_failure)
    try:
        with engine.connect() as holder:
            holder.execute(m.users.update().values(password_hash='held'))
            with pytest.raises(SessionStorageError, match='^session_storage_unavailable$'):
                repo.revoke(digest(), 101)
            holder.rollback()
    finally:
        event.remove(engine, 'connect', immediate_failure)
    assert repo.lookup(digest()).revoked_at_us is None
    assert repo.revoke(digest(), 102) == 'revoked'


def test_p2_cycle_preserves_t07(tmp_path):
    path = tmp_path / 'cycle.sqlite'
    config = cfg(path)
    command.upgrade(config, '0001')
    engine = create_sqlite_engine(path)
    try:
        with engine.begin() as c:
            c.execute(m.roles.insert().values(id=1, name='Administrator'))
            c.execute(m.users.insert().values(id=1, username='preserved', password_hash='test-hash', role_id=1))
            c.execute(m.devices.insert().values(id=1, name='preserved', ipv4_address=1))
        with engine.connect() as c:
            before = c.exec_driver_sql("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND name NOT LIKE 'alembic%' ORDER BY name").all()
        command.upgrade(config, 'head')
        command.upgrade(config, 'head')
        command.check(config)
        SessionRepository(engine).insert(digest(), 1, 'test-hash', 100)
        command.downgrade(config, '0001')
        with engine.connect() as c:
            assert c.exec_driver_sql("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND name NOT LIKE 'alembic%' ORDER BY name").all() == before
            assert c.scalar(select(m.users.c.username)) == 'preserved'
            assert c.scalar(select(m.devices.c.name)) == 'preserved'
            assert 'auth_sessions' not in inspect(c).get_table_names()
        command.upgrade(config, 'head')
        command.check(config)
        with engine.connect() as c:
            assert c.scalar(select(m.auth_sessions.c.token_digest)) is None
            assert c.exec_driver_sql('PRAGMA integrity_check').scalar() == 'ok'
            assert c.exec_driver_sql('PRAGMA foreign_key_check').all() == []
    finally:
        engine.dispose()


@pytest.mark.parametrize('operation', ['insert', 'revoke', 'cleanup'])
def test_commit_failure_rolls_back_each_mutation(db, operation):
    engine, repo = db
    repo.insert(digest(), 1, 'test-hash', 100)
    original = engine.dialect.do_commit
    def failure(connection):
        raise sqlite3.OperationalError('sensitive commit detail')
    engine.dialect.do_commit = failure
    try:
        with pytest.raises(SessionStorageError, match='^session_storage_unavailable$'):
            if operation == 'insert':
                repo.insert(digest(1), 1, 'test-hash', 100)
            elif operation == 'revoke':
                repo.revoke(digest(), 101)
            else:
                repo.cleanup(100+IDLE_US)
    finally:
        engine.dialect.do_commit = original
    assert repo.lookup(digest(1)) is None
    assert repo.lookup(digest()).revoked_at_us is None


def test_concurrent_activity_is_monotonic(db):
    _, repo = db
    repo.insert(digest(), 1, 'test-hash', 100)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda now: repo.touch(digest(), now, allowed_roles={'Administrator'}), [101, 102]))
    assert results[1] == (1, 'Administrator')
    assert repo.lookup(digest()).last_seen_at_us == 102


def test_cleanup_absolute_expiry_and_no_implicit_lookup_cleanup(db):
    engine, repo = db
    repo.insert(digest(), 1, 'test-hash', 100)
    with engine.begin() as c:
        c.execute(m.auth_sessions.update().values(last_seen_at_us=100+ABSOLUTE_US-1))
    assert repo.cleanup(100+ABSOLUTE_US-1) == 0
    assert repo.lookup(digest()) is not None
    assert repo.cleanup(100+ABSOLUTE_US) == 1


@pytest.mark.parametrize('now', [-1, True, 1.5, 2**63])
def test_invalid_repository_times(db, now):
    _, repo = db
    for operation in (lambda: repo.insert(digest(), 1, 'test-hash', now),
                      lambda: repo.touch(digest(), now, allowed_roles={'Administrator'}),
                      lambda: repo.revoke(digest(), now), lambda: repo.cleanup(now)):
        with pytest.raises(ValueError, match='^invalid_session_time$'):
            operation()
