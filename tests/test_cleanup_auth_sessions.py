"""P5 cleanup delegates to real P2 storage; DELETE-only bounded transactions."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
from pathlib import Path
import threading
import time

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import event, select

from network_monitoring.infrastructure.auth import maintenance as ops
from network_monitoring.infrastructure.persistence.models import auth_sessions as sessions, roles, users
from network_monitoring.infrastructure.persistence.sessions import ABSOLUTE_US, IDLE_US, SessionRepository

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('cleanup_cli', ROOT / 'scripts/cleanup_auth_sessions.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
NOW = ABSOLUTE_US * 2


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / 'cleanup.sqlite'
    cfg = Config(str(ROOT / 'alembic.ini'))
    cfg.attributes['database_path'] = path
    command.upgrade(cfg, '0002')
    engine = ops.open_maintenance_engine(path)
    with engine.begin() as c:
        c.execute(roles.insert().values(id=1, name='Administrator'))
        c.execute(users.insert().values(id=1, username='test-fixture', password_hash='not-a-login-hash', role_id=1))
    monkeypatch.setattr(ops.time, 'time_ns', lambda: NOW * 1000 + 999)
    try:
        yield path, engine
        with engine.connect() as c:
            assert c.exec_driver_sql('PRAGMA integrity_check').scalar() == 'ok'
            assert c.exec_driver_sql('PRAGMA foreign_key_check').all() == []
            assert [c.exec_driver_sql(f'PRAGMA {p}').scalar() for p in
                    ('journal_mode', 'synchronous', 'foreign_keys', 'busy_timeout')] == ['delete', 2, 1, 5000]
    finally:
        engine.dispose()


def row(n, *, created=NOW-1, seen=NOW-1, revoked=None):
    return dict(token_digest=f'{n:064x}', user_id=1, created_at_us=created,
                last_seen_at_us=seen, absolute_expires_at_us=created+ABSOLUTE_US, revoked_at_us=revoked)


def records(engine):
    with engine.begin() as c:
        return c.execute(select(sessions).order_by(sessions.c.token_digest)).all()


@pytest.mark.parametrize('kind,removed', [
    ('revoked', True), ('absolute_before', False), ('absolute_equal', True), ('absolute_after', True),
    ('idle_before', False), ('idle_equal', True), ('idle_after', True), ('active', False),
])
def test_eligibility_precise_boundaries(database, kind, removed):
    path, engine = database
    changes = {'revoked': dict(revoked=NOW),
               'absolute_before': dict(created=NOW-ABSOLUTE_US+1),
               'absolute_equal': dict(created=NOW-ABSOLUTE_US),
               'absolute_after': dict(created=NOW-ABSOLUTE_US-1, seen=NOW-2),
               'idle_before': dict(created=NOW-IDLE_US-1, seen=NOW-IDLE_US+1),
               'idle_equal': dict(created=NOW-IDLE_US-1, seen=NOW-IDLE_US),
               'idle_after': dict(created=NOW-IDLE_US-1, seen=NOW-IDLE_US-1), 'active': {}}[kind]
    with engine.begin() as c:
        c.execute(sessions.insert().values(**row(0, **changes)))
    before = records(engine)
    assert ops.cleanup_sessions(engine) == int(removed)
    assert records(engine) == ([] if removed else before)


@pytest.mark.parametrize('batches', range(1, 11))
def test_maximum_100_each_batch_10_per_invocation(database, batches):
    path, engine = database
    with engine.begin() as c:
        c.execute(sessions.insert(), [row(n, revoked=NOW) for n in range(1250)])
        c.execute(sessions.insert().values(**row(2000)))
    deleted_per_batch = []
    begins = []
    def after(c, cursor, statement, params, context, many):
        if statement.startswith('DELETE FROM auth_sessions'):
            deleted_per_batch.append(cursor.rowcount)
        if statement.startswith('BEGIN'):
            begins.append(statement)
    event.listen(engine, 'after_cursor_execute', after)
    assert ops.cleanup_sessions(engine, batches=batches) == batches*100
    assert deleted_per_batch == [100]*batches
    assert begins == ['BEGIN IMMEDIATE']*batches
    remaining = records(engine)
    assert len(remaining) == 1251-batches*100
    assert remaining[-1].token_digest == f'{2000:064x}'


def test_cli_default_maximum_and_second_invocation_recovery(database, capsys):
    path, engine = database
    with engine.begin() as c:
        c.execute(sessions.insert(), [row(n, revoked=NOW) for n in range(1250)])
        c.execute(sessions.insert().values(**row(2000)))
    assert cli.main(['--database', str(path)]) == 0
    assert capsys.readouterr().out == 'Session cleanup complete: 1000 rows deleted.\n'
    assert len(records(engine)) == 251
    assert cli.main(['--database', str(path)]) == 0
    assert capsys.readouterr().out == 'Session cleanup complete: 250 rows deleted.\n'
    assert records(engine)[0].token_digest == f'{2000:064x}'
    assert cli.main(['--database', str(path)]) == 0
    assert capsys.readouterr().out == 'Session cleanup complete: 0 rows deleted.\n'


@pytest.mark.parametrize('value', ['0', '-1', '11', '1000000', '1.0', 'True', '+1', '01', ' 1', '1 ', '١', 'nan'])
def test_invalid_cli_batch_counts_no_storage_access(database, monkeypatch, capsys, value):
    path, engine = database
    monkeypatch.setattr(cli, 'open_maintenance_engine', lambda _: pytest.fail('invalid count opened storage'))
    with pytest.raises(SystemExit) as exc:
        cli.main(['--database', str(path), '--batches', value])
    assert exc.value.code == 2
    assert 'Invalid arguments.' in capsys.readouterr().err


@pytest.mark.parametrize('value', [0, -1, 11, True, 1.0, '1', None])
def test_adapter_retains_strict_p2_count_contract(database, value):
    with pytest.raises(ValueError, match='invalid_cleanup_batches'):
        ops.cleanup_sessions(database[1], batches=value)


def test_batch_failure_keeps_prior_commit_rolls_back_failed_batch_and_recovers(database, capsys):
    path, engine = database
    with engine.begin() as c:
        c.execute(sessions.insert(), [row(n, revoked=NOW) for n in range(250)])
        c.exec_driver_sql("CREATE TRIGGER fail_cleanup BEFORE DELETE ON auth_sessions "
                         f"WHEN OLD.token_digest='{100:064x}' BEGIN SELECT RAISE(ABORT, 'private failure'); END")
    assert cli.main(['--database', str(path)]) == 4
    remaining = records(engine)
    assert len(remaining) == 150 and remaining[0].token_digest == f'{100:064x}'
    output = capsys.readouterr()
    assert 'earlier batches may have committed' in output.err
    assert all(v not in output.out+output.err for v in ('private failure', 'DELETE FROM', f'{100:064x}'))
    with engine.begin() as c:
        c.exec_driver_sql('DROP TRIGGER fail_cleanup')
    assert cli.main(['--database', str(path)]) == 0
    assert records(engine) == []


def test_forced_busy_failure_is_bounded_no_retry_and_recovers(database, capsys):
    path, engine = database
    with engine.begin() as c:
        c.execute(sessions.insert().values(**row(1, revoked=NOW)))
    before = records(engine)
    with engine.connect().execution_options(sqlite_begin_immediate=True) as lock:
        with lock.begin():
            start = time.monotonic()
            assert cli.main(['--database', str(path)]) == 4
            elapsed = time.monotonic()-start
    assert 4.5 <= elapsed < 12
    assert records(engine) == before
    assert 'locked' not in capsys.readouterr().err
    assert cli.main(['--database', str(path)]) == 0
    assert records(engine) == []


def test_concurrent_cleanup_touch_revoke_independent_transactions(database):
    path, engine = database
    with engine.begin() as c:
        c.execute(sessions.insert(), [row(n, revoked=NOW) for n in range(200)])
        c.execute(sessions.insert(), [row(1000), row(1001)])
    repository = SessionRepository(engine)
    barrier = threading.Barrier(3)
    def cleanup():
        barrier.wait(timeout=10)
        return ops.cleanup_sessions(engine)
    def touch():
        barrier.wait(timeout=10)
        return repository.touch(f'{1000:064x}', NOW, allowed_roles={'Administrator'})
    def revoke():
        barrier.wait(timeout=10)
        return repository.revoke(f'{1001:064x}', NOW)
    with ThreadPoolExecutor(max_workers=3) as executor:
        a, b, c = [executor.submit(fn) for fn in (cleanup, touch, revoke)]
        assert a.result(timeout=15) in {200, 201}
        assert b.result(timeout=15) == (1, 'Administrator')
        assert c.result(timeout=15) == 'revoked'
    active = repository.lookup(f'{1000:064x}')
    assert active.last_seen_at_us == NOW and active.revoked_at_us is None
    terminal = repository.lookup(f'{1001:064x}')
    assert terminal is None or terminal.revoked_at_us == NOW


def test_cli_no_eligible_sessions_and_missing_file_fail_safe(database, tmp_path, capsys):
    path, engine = database
    assert cli.main(['--database', str(path), '--batches', '1']) == 0
    assert '0 rows deleted' in capsys.readouterr().out
    missing = tmp_path / 'missing.sqlite'
    assert cli.main(['--database', str(missing)]) == 4
    assert not missing.exists()
