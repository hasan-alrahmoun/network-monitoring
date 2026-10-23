"""P5 offline bootstrap: real disposable revision-0002 DELETE databases."""
import importlib.util
import json
import logging
from pathlib import Path
import secrets
import subprocess
import sys
import time
import warnings

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import event, select

from network_monitoring.infrastructure.auth import maintenance as ops
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.models import metadata, roles, users
from network_monitoring.infrastructure.security.passwords import Argon2Passwords, PasswordServiceError, supported_hash

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('bootstrap_cli', ROOT / 'scripts/bootstrap_admin.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


def config(path):
    cfg = Config(str(ROOT / 'alembic.ini'))
    cfg.attributes['database_path'] = path
    return cfg


@pytest.fixture
def database(tmp_path):
    path = tmp_path / 'private #target.sqlite'
    command.upgrade(config(path), '0002')
    engine = ops.open_maintenance_engine(path)
    try:
        yield path, engine
        with engine.connect() as c:
            assert c.exec_driver_sql('PRAGMA integrity_check').scalar() == 'ok'
            assert c.exec_driver_sql('PRAGMA foreign_key_check').all() == []
            assert [c.exec_driver_sql(f'PRAGMA {p}').scalar() for p in
                    ('journal_mode', 'synchronous', 'foreign_keys', 'busy_timeout')] == ['delete', 2, 1, 5000]
    finally:
        engine.dispose()


@pytest.fixture(scope='module')
def real_passwords():
    return Argon2Passwords()


@pytest.fixture
def fast_hash(monkeypatch, real_passwords):
    # Only hashing is substituted for transaction tests, never SQLite persistence.
    encoded = real_passwords._dummy
    class Passwords:
        def hash(self, password):
            return encoded
    monkeypatch.setattr(ops, 'Argon2Passwords', Passwords)
    return encoded


def prompts(monkeypatch, username=' operator ', password=None, confirmation=None):
    password = password if password is not None else secrets.token_urlsafe(24)
    answers = iter([password, password if confirmation is None else confirmation])
    monkeypatch.setattr('builtins.input', lambda prompt: username)
    monkeypatch.setattr(cli.getpass, 'getpass', lambda prompt: next(answers))
    return password


def counts(engine):
    with engine.begin() as c:
        return c.execute(select(roles)).all(), c.execute(select(users)).all()


def test_success_real_profile_hidden_prompts_and_no_leak(database, monkeypatch, real_passwords, capsys, caplog):
    path, engine = database
    password = prompts(monkeypatch, username=' 管理员 Case ')
    caplog.set_level(logging.DEBUG, logger='sqlalchemy.engine')
    assert cli.main(['--database', str(path)]) == 0
    cli_logs = caplog.text
    caplog.set_level(logging.WARNING, logger='sqlalchemy.engine')
    with engine.begin() as c:
        record = c.execute(select(users, roles.c.name).join(roles)).one()
        assert record.username == ' 管理员 Case '
        assert record.enabled is True and record.name == 'Administrator'
        assert supported_hash(record.password_hash)
        assert real_passwords.verify(password, record.password_hash)
        assert set(c.scalars(select(roles.c.name))) == {'Administrator', 'Viewer'}
    output = capsys.readouterr()
    assert password not in output.out + output.err + cli_logs
    assert record.password_hash not in output.out + output.err + cli_logs


@pytest.mark.parametrize('username,password', [
    ('', 'x'*15), ('x'*129, 'x'*15), ('a\n', 'x'*15), ('a\x7f', 'x'*15),
    ('a\0', 'x'*15), ('\ud800', 'x'*15), ('valid', ''), ('valid', 'x'*14),
    ('valid', 'x'*129), ('valid', 'x'*15+'\0'), ('valid', '\ud800'*15),
])
def test_invalid_inputs_do_not_hash_or_write(database, monkeypatch, username, password, capsys):
    path, engine = database
    prompts(monkeypatch, username, password)
    monkeypatch.setattr(ops, 'Argon2Passwords', lambda: pytest.fail('invalid input reached hashing'))
    assert cli.main(['--database', str(path)]) == 2
    assert counts(engine) == ([], [])
    assert 'Traceback' not in capsys.readouterr().err


@pytest.mark.parametrize('username,password', [
    (' ', ' '*15), (' Case ', ' '*128), ('😀'*128, '😀'*128), ('é', 'e\u0301'*8),
])
def test_unicode_whitespace_and_maximum_preserved(database, monkeypatch, fast_hash, username, password):
    path, engine = database
    prompts(monkeypatch, username, password)
    assert cli.main(['--database', str(path)]) == 0
    assert counts(engine)[1][0].username == username


def test_confirmation_mismatch_no_hash_or_write(database, monkeypatch, capsys):
    path, engine = database
    secret = prompts(monkeypatch, confirmation='different')
    monkeypatch.setattr(ops, 'Argon2Passwords', lambda: pytest.fail('mismatch reached hashing'))
    assert cli.main(['--database', str(path)]) == 2
    assert counts(engine) == ([], [])
    assert secret not in capsys.readouterr().err


@pytest.mark.parametrize('enabled', [True, False])
def test_any_existing_user_closes_bootstrap(database, monkeypatch, fast_hash, enabled):
    path, engine = database
    with engine.begin() as c:
        c.execute(roles.insert().values(id=91, name='Viewer'))
        c.execute(users.insert().values(username='existing', role_id=91, password_hash=fast_hash, enabled=enabled))
    before = counts(engine)
    prompts(monkeypatch)
    assert cli.main(['--database', str(path)]) == 3
    assert counts(engine) == before


@pytest.mark.parametrize('existing', [(), ('Administrator',), ('Viewer',), ('Administrator', 'Viewer')])
def test_existing_fixed_roles_reused(database, monkeypatch, fast_hash, existing):
    path, engine = database
    with engine.begin() as c:
        for i, name in enumerate(existing, 101):
            c.execute(roles.insert().values(id=i, name=name))
    prompts(monkeypatch)
    assert cli.main(['--database', str(path)]) == 0
    role_rows, user_rows = counts(engine)
    assert len(role_rows) == 2 and len(user_rows) == 1
    for i, name in enumerate(existing, 101):
        assert (i, name) in role_rows


def test_hash_before_write_reservation_and_no_nested_begin(database, monkeypatch, fast_hash):
    path, engine = database
    statements = []
    event.listen(engine, 'before_cursor_execute', lambda c, cursor, sql, params, ctx, many: statements.append(sql))
    class Passwords:
        def hash(self, password):
            assert statements == []
            return fast_hash
    monkeypatch.setattr(ops, 'Argon2Passwords', Passwords)
    ops.bootstrap_admin(engine, 'operator', secrets.token_urlsafe(24))
    assert [sql for sql in statements if sql.startswith('BEGIN')] == ['BEGIN IMMEDIATE']


def test_insertion_failure_rolls_back_roles_and_account(database, monkeypatch, fast_hash, capsys):
    path, engine = database
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TRIGGER fail_bootstrap BEFORE INSERT ON users BEGIN SELECT RAISE(ABORT, 'private failure'); END")
    secret = prompts(monkeypatch)
    assert cli.main(['--database', str(path)]) == 4
    assert counts(engine) == ([], [])
    output = capsys.readouterr()
    assert all(v not in output.out + output.err for v in (secret, fast_hash, 'private failure', 'INSERT INTO'))


def test_hash_failure_no_mutations(database, monkeypatch, capsys):
    path, engine = database
    secret = prompts(monkeypatch)
    class Passwords:
        def hash(self, password):
            raise RuntimeError(password)
    monkeypatch.setattr(ops, 'Argon2Passwords', Passwords)
    before = path.read_bytes()
    assert cli.main(['--database', str(path)]) == 4
    assert path.read_bytes() == before and counts(engine) == ([], [])
    assert secret not in capsys.readouterr().err


def test_busy_bounded_no_retry_then_recovery(database, monkeypatch, fast_hash, capsys):
    path, engine = database
    prompts(monkeypatch)
    with engine.connect().execution_options(sqlite_begin_immediate=True) as lock:
        with lock.begin():
            start = time.monotonic()
            assert cli.main(['--database', str(path)]) == 4
            elapsed = time.monotonic() - start
    assert 4.5 <= elapsed < 12
    assert counts(engine) == ([], [])
    assert 'locked' not in capsys.readouterr().err
    prompts(monkeypatch)
    assert cli.main(['--database', str(path)]) == 0


@pytest.mark.parametrize('kind', ['missing', 'empty', '0001', 'wrong', 'missing_table', 'missing_trigger', 'changed_trigger'])
def test_invalid_database_fails_without_creation_or_mutation(tmp_path, monkeypatch, kind, capsys):
    path = tmp_path / 'invalid.sqlite'
    if kind != 'missing':
        if kind == 'empty':
            path.touch()
        else:
            command.upgrade(config(path), '0001' if kind == '0001' else '0002')
            engine = create_sqlite_engine(path)
            with engine.begin() as c:
                if kind == 'wrong':
                    c.exec_driver_sql("UPDATE alembic_version SET version_num='9999'")
                if kind == 'missing_table':
                    c.exec_driver_sql('DROP TABLE auth_sessions')
                if kind in {'missing_trigger', 'changed_trigger'}:
                    c.exec_driver_sql('DROP TRIGGER auth_sessions_update_guard')
                if kind == 'changed_trigger':
                    c.exec_driver_sql('CREATE TRIGGER auth_sessions_update_guard BEFORE UPDATE ON auth_sessions BEGIN SELECT 1; END')
            engine.dispose()
    before = path.read_bytes() if path.exists() else None
    monkeypatch.setattr('builtins.input', lambda _: pytest.fail('invalid database prompted'))
    assert cli.main(['--database', str(path)]) == 4
    assert (path.read_bytes() if path.exists() else None) == before
    assert not list(tmp_path.glob('*-journal'))
    assert 'Traceback' not in capsys.readouterr().err


def test_missing_between_preflight_and_connection_never_created(database):
    path, engine = database
    existing = create_sqlite_engine(path, require_existing=True)
    moved = path.with_suffix('.temporarily-moved')
    path.rename(moved)
    try:
        with pytest.raises(Exception):
            existing.connect()
        assert not path.exists()
    finally:
        existing.dispose()
        moved.rename(path)


@pytest.mark.parametrize('stage', ['construction', 'hash'])
def test_password_service_safe_exit_status(database, monkeypatch, stage, capsys):
    path, engine = database
    secret = prompts(monkeypatch)
    class Passwords:
        def __init__(self):
            if stage == 'construction':
                raise PasswordServiceError(secret)
        def hash(self, password):
            raise PasswordServiceError(password)
    monkeypatch.setattr(ops, 'Argon2Passwords', Passwords)
    assert cli.main(['--database', str(path)]) == 5
    assert counts(engine) == ([], [])
    assert secret not in capsys.readouterr().err


def test_metadata_created_security_schema_is_equivalent(tmp_path):
    path = tmp_path / 'metadata.sqlite'
    engine = create_sqlite_engine(path)
    try:
        metadata.create_all(engine)
        with engine.begin() as c:
            c.exec_driver_sql('CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)')
            c.exec_driver_sql("INSERT INTO alembic_version VALUES ('0002')")
        checked = ops.open_maintenance_engine(path)
        checked.dispose()
    finally:
        engine.dispose()


def test_database_selection_required_absolute_and_no_password_args(database, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main([])
    assert exc.value.code == 2
    assert cli.main(['--database', database[0].name]) == 4
    assert 'Traceback' not in capsys.readouterr().err


def test_echo_fallback_interrupt_and_eof_fail_closed(database, monkeypatch, capsys):
    path, engine = database
    for exception, expected in [(EOFError(), 2), (KeyboardInterrupt(), 130), (cli.getpass.GetPassWarning(), 2)]:
        prompts(monkeypatch)
        def fail(prompt):
            raise exception
        monkeypatch.setattr(cli.getpass, 'getpass', fail)
        assert cli.main(['--database', str(path)]) == expected
    def fallback(prompt):
        warnings.warn('unsafe input', cli.getpass.GetPassWarning)
        pytest.fail('echo fallback continued')
    monkeypatch.setattr(cli.getpass, 'getpass', fallback)
    assert cli.main(['--database', str(path)]) == 2
    assert counts(engine) == ([], [])


def test_no_password_argument_environment_or_automatic_bootstrap(database, monkeypatch, capsys):
    path, engine = database
    secret = secrets.token_urlsafe(24)
    for flag in ('--password', '--username', '--pass', '--database-uri'):
        with pytest.raises(SystemExit) as exc:
            cli.main(['--database', str(path), flag, secret])
        assert exc.value.code == 2
        assert secret not in capsys.readouterr().err
    monkeypatch.setenv('NM_BOOTSTRAP_PASSWORD', secret)
    monkeypatch.setattr('builtins.input', lambda _: (_ for _ in ()).throw(EOFError()))
    assert cli.main(['--database', str(path)]) == 2
    assert counts(engine) == ([], [])


def test_two_independent_cli_processes_exactly_one_commit(database, tmp_path, capsys):
    path, engine = database
    # The harness replaces terminal prompts only; both children execute the real
    # CLI, P1 Argon2 service and dedicated P5/P2 SQLite transactions. No secrets
    # are passed through argv, environment, logs, barrier files or stored evidence.
    driver = tmp_path / 'race_driver.py'
    driver.write_text('''import importlib.util, secrets, sys, time
from pathlib import Path
import network_monitoring.infrastructure.auth.maintenance as ops
spec = importlib.util.spec_from_file_location('cli', sys.argv[1])
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
marker, release = Path(sys.argv[3]), Path(sys.argv[4])
original = ops.Argon2Passwords
class Passwords(original):
    def hash(self, password):
        result = super().hash(password)
        marker.write_text('ready')
        deadline = time.monotonic() + 15
        while not release.exists():
            if time.monotonic() >= deadline: raise RuntimeError('barrier_timeout')
            time.sleep(.01)
        return result
ops.Argon2Passwords = Passwords
secret = secrets.token_urlsafe(24)
import builtins
builtins.input = lambda prompt: marker.name
cli.getpass.getpass = lambda prompt: secret
raise SystemExit(cli.main(['--database', sys.argv[2]]))
''', encoding='utf-8')
    release = tmp_path / 'release'
    commands = [[sys.executable, '-W', 'error', str(driver), str(ROOT / 'scripts/bootstrap_admin.py'),
                 str(path), str(tmp_path / f'candidate-{n}'), str(release)] for n in range(2)]
    processes = []
    try:
        for args in commands:
            processes.append(subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                               text=True, encoding='utf-8'))
        deadline = time.monotonic() + 20
        while not all((tmp_path / f'candidate-{n}').exists() for n in range(2)):
            assert all(p.poll() is None for p in processes), 'CLI exited before race barrier'
            assert time.monotonic() < deadline, 'race barrier timeout'
            time.sleep(.01)
        release.touch()
        outputs = [p.communicate(timeout=20) for p in processes]
        assert sorted(p.returncode for p in processes) == [0, 3]
        assert all('Traceback' not in out + err and '$argon2' not in out + err for out, err in outputs)
        role_rows, user_rows = counts(engine)
        assert len(role_rows) == 2 and len(user_rows) == 1
        assert user_rows[0].enabled and supported_hash(user_rows[0].password_hash)
        print('P5_BOOTSTRAP_RACE ' + json.dumps({'processes': 2, 'hashed_before_release': 2,
              'successful': 1, 'refused': 1, 'users': len(user_rows), 'roles': len(role_rows),
              'secret_in_argv': False}))
    finally:
        release.touch()
        for p in processes:
            if p.poll() is None:
                p.kill()
                p.communicate(timeout=5)
