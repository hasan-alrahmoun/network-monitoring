"""Narrow offline maintenance adapters; no startup provisioning or migration."""
from pathlib import Path
import re
import time

from sqlalchemy import CheckConstraint, inspect, select, UniqueConstraint

from network_monitoring.application.security import validate_password, validate_username
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.models import auth_sessions, roles, users
from network_monitoring.infrastructure.persistence.sessions import SessionRepository
from network_monitoring.infrastructure.security.passwords import Argon2Passwords


class BootstrapRefused(RuntimeError):
    """Any existing user (including disabled users) closes bootstrap forever."""


def _sql(value):
    return re.sub(r'\s+', ' ', str(value)).strip()


# Frozen P2 trigger contract, checked read-only alongside reflected constraints.
# This is schema validation, not protection against a privileged database writer.
_SESSION_GUARD = """CREATE TRIGGER auth_sessions_update_guard
BEFORE UPDATE ON auth_sessions
WHEN NEW.token_digest IS NOT OLD.token_digest OR NEW.user_id IS NOT OLD.user_id
 OR NEW.created_at_us IS NOT OLD.created_at_us
 OR NEW.absolute_expires_at_us IS NOT OLD.absolute_expires_at_us
 OR NEW.last_seen_at_us < OLD.last_seen_at_us
 OR (OLD.revoked_at_us IS NOT NULL AND
     (NEW.revoked_at_us IS NOT OLD.revoked_at_us OR NEW.last_seen_at_us IS NOT OLD.last_seen_at_us))
BEGIN SELECT RAISE(ABORT, 'Invalid session update'); END"""


def _validate_schema(c):
    if c.exec_driver_sql('SELECT version_num FROM alembic_version').scalars().all() not in (['0002'],['0003'],['0004'],['0005'],['0006'],['0007']):
        raise ValueError('invalid_database_revision')
    inspector = inspect(c)
    for table in (roles, users, auth_sessions):
        columns = inspector.get_columns(table.name)
        if [(v['name'], str(v['type']), v['nullable']) for v in columns] != [
                (v.name, str(v.type), v.nullable) for v in table.columns]:
            raise ValueError('invalid_database_schema')
        if inspector.get_pk_constraint(table.name)['constrained_columns'] != [
                v.name for v in table.primary_key.columns]:
            raise ValueError('invalid_database_schema')
        checks = {(v['name'], _sql(v['sqltext'])) for v in inspector.get_check_constraints(table.name)}
        expected = {(v.name, _sql(v.sqltext.compile(dialect=c.dialect, compile_kwargs={
            'literal_binds': True, 'include_table': False})))
                    for v in table.constraints if isinstance(v, CheckConstraint)}
        unique = {tuple(v['column_names']) for v in inspector.get_unique_constraints(table.name)}
        expected_unique = {tuple(v.name for v in item.columns) for item in table.constraints
                           if isinstance(item, UniqueConstraint)}
        foreign = {(tuple(v['constrained_columns']), v['referred_table'], tuple(v['referred_columns']),
                    v['options'].get('ondelete')) for v in inspector.get_foreign_keys(table.name)}
        expected_foreign = {(tuple(v.name for v in item.columns), item.referred_table.name,
                             tuple(v.column.name for v in item.elements), item.ondelete)
                            for item in table.foreign_key_constraints}
        indexes = {(v['name'], tuple(v['column_names']), bool(v['unique']))
                   for v in inspector.get_indexes(table.name)}
        expected_indexes = {(v.name, tuple(col.name for col in v.columns), bool(v.unique))
                            for v in table.indexes}
        if (checks != expected or unique != expected_unique or foreign != expected_foreign
                or indexes != expected_indexes):
            raise ValueError('invalid_database_schema')
    guard = c.exec_driver_sql("SELECT sql FROM sqlite_schema WHERE type='trigger' "
                             "AND name='auth_sessions_update_guard'").scalar_one_or_none()
    if _sql(guard) != _sql(_SESSION_GUARD):
        raise ValueError('invalid_database_schema')


def open_maintenance_engine(path):
    """Explicit absolute file, supported revision 0002..0007; never migrate it."""
    path = Path(path)
    if not path.is_absolute() or not path.is_file():
        raise ValueError('invalid_database_configuration')
    engine = create_sqlite_engine(path, require_existing=True)
    try:
        with engine.connect() as c:
            _validate_schema(c)
    except BaseException:
        engine.dispose()
        raise
    return engine


def bootstrap_admin(engine, username, password):
    """Hash before acquiring the dedicated write reservation; return after commit.

    A failure propagates to the CLI's fixed diagnostic boundary. No retries,
    role writes outside this transaction, general user management or secrets in
    returned values. Each CLI process performs only its single synchronous hash.
    """
    validate_username(username)
    validate_password(password, new=True)
    encoded = Argon2Passwords().hash(password)
    with engine.connect().execution_options(sqlite_begin_immediate=True) as c:
        with c.begin():
            if c.scalar(select(users.c.id).limit(1)) is not None:
                raise BootstrapRefused('bootstrap_refused')
            administrator = None
            for name in ('Administrator', 'Viewer'):
                role_id = c.scalar(select(roles.c.id).where(roles.c.name == name))
                if role_id is None:
                    role_id = c.execute(roles.insert().values(name=name)).inserted_primary_key[0]
                if name == 'Administrator':
                    administrator = role_id
            c.execute(users.insert().values(username=username, password_hash=encoded,
                                           role_id=administrator, enabled=True))


def cleanup_sessions(engine, *, batches=10):
    # Capture one integer UTC microsecond instant for all independently committed
    # batches. P2 validates count/time and enforces <=100 rows per transaction.
    return SessionRepository(engine).cleanup(time.time_ns() // 1000, batches=batches)
