"""Digest-only persistence operations. Callers handle credentials, CSRF and policy.

Every public operation owns its transaction and returns only after commit.
No retry, connection sharing, implicit migration, raw token or principal cache.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import re

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError

from .models import auth_sessions as sessions, users, roles

ABSOLUTE_US = 43_200_000_000
IDLE_US = 1_800_000_000
MAX_CREATED_US = 9_223_371_993_654_775_807
CAPACITY = 10_000


class SessionStorageError(RuntimeError):
    pass


class SessionCapacityError(SessionStorageError):
    pass


@dataclass(frozen=True, repr=False)
class SessionRecord:
    token_digest: str
    user_id: int
    created_at_us: int
    last_seen_at_us: int
    absolute_expires_at_us: int
    revoked_at_us: int | None


def _digest(value):
    if not isinstance(value, str) or re.fullmatch('[0-9a-f]{64}', value) is None:
        raise ValueError('invalid_session_digest')


def _time(value, maximum=2**63-1):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError('invalid_session_time')


def _eligible(now):
    return or_(sessions.c.revoked_at_us.is_not(None),
               sessions.c.absolute_expires_at_us <= now,
               sessions.c.last_seen_at_us <= now - IDLE_US)


def _cleanup(connection, now):
    candidates = select(sessions.c.token_digest).where(_eligible(now)).order_by(
        sessions.c.token_digest).limit(100)
    return connection.execute(delete(sessions).where(
        sessions.c.token_digest.in_(candidates))).rowcount


class SessionRepository:
    def __init__(self, engine):
        self.engine = engine

    @contextmanager
    def _transaction(self, *, write=False):
        try:
            with self.engine.connect() as connection:
                if write:
                    connection = connection.execution_options(sqlite_begin_immediate=True)
                with connection.begin():
                    yield connection
        except SQLAlchemyError:
            raise SessionStorageError('session_storage_unavailable') from None

    def insert(self, digest, user_id, expected_password_hash, now):
        """Recheck the verified account/hash inside the count/insert reservation.

        False means the account changed; capacity failure raises separately.
        Token generation and password verification belong to the caller.
        """
        _digest(digest)
        _time(now, MAX_CREATED_US)
        if type(user_id) is not int or not isinstance(expected_password_hash, str):
            raise ValueError('invalid_session_account')
        with self._transaction(write=True) as c:
            valid = c.scalar(select(users.c.id).where(
                users.c.id == user_id, users.c.enabled == True,
                users.c.password_hash == expected_password_hash))
            if valid is None:
                return False
            if c.scalar(select(func.count()).select_from(sessions)) >= CAPACITY:
                _cleanup(c, now)
                if c.scalar(select(func.count()).select_from(sessions)) >= CAPACITY:
                    raise SessionCapacityError('session_capacity_unavailable')
            c.execute(sessions.insert().values(token_digest=digest, user_id=user_id,
                created_at_us=now, last_seen_at_us=now, absolute_expires_at_us=now+ABSOLUTE_US))
        return True

    def lookup(self, digest):
        """Raw storage record, including expired/revoked rows; never a principal."""
        _digest(digest)
        with self._transaction() as c:
            row = c.execute(select(sessions).where(sessions.c.token_digest == digest)).mappings().one_or_none()
            result = SessionRecord(**row) if row is not None else None
        return result

    def touch(self, digest, now, *, allowed_roles):
        """Conditional storage update after caller selects required capability roles.

        Return current account ID/role only after commit, or None. No application
        capability mapping is defined here. Unknown roles always fail closed.
        A supplied clock is evaluated once after BEGIN IMMEDIATE succeeds;
        integer inputs preserve explicit deterministic storage/test operations.
        """
        _digest(digest)
        if not callable(now):
            _time(now)
        allowed = frozenset(allowed_roles)
        if not allowed <= {'Administrator', 'Viewer'}:
            raise ValueError('invalid_session_roles')
        with self._transaction(write=True) as c:
            now = now() if callable(now) else now
            _time(now)
            account = select(users.c.id).join(roles).where(
                users.c.enabled == True, roles.c.name.in_(allowed))
            changed = c.execute(update(sessions).where(
                sessions.c.token_digest == digest, sessions.c.revoked_at_us.is_(None),
                sessions.c.user_id.in_(account), sessions.c.created_at_us <= now,
                sessions.c.last_seen_at_us <= now, sessions.c.last_seen_at_us > now-IDLE_US,
                sessions.c.absolute_expires_at_us > now).values(last_seen_at_us=now)).rowcount
            result = None
            if changed == 1:
                result = c.execute(select(users.c.id, roles.c.name).join(roles).join(
                    sessions, sessions.c.user_id == users.c.id).where(
                    sessions.c.token_digest == digest)).one()
        return result

    def revoke(self, digest, now):
        """Terminal storage operation: revoked, already_revoked, missing or clock_invalid.

        Expiry/enabled status do not prevent revocation. Caller must first check
        cookie syntax, origin and bound CSRF; this method authorizes no request.
        """
        _digest(digest)
        _time(now)
        with self._transaction(write=True) as c:
            changed = c.execute(update(sessions).where(
                sessions.c.token_digest == digest, sessions.c.revoked_at_us.is_(None),
                sessions.c.created_at_us <= now).values(revoked_at_us=now)).rowcount
            if changed == 1:
                result = 'revoked'
            else:
                row = c.execute(select(sessions.c.revoked_at_us).where(
                    sessions.c.token_digest == digest)).one_or_none()
                result = 'missing' if row is None else ('already_revoked' if row[0] is not None else 'clock_invalid')
        return result

    def cleanup(self, now, *, batches=10):
        """Offline primitive: <=10 independent transactions, <=100 rows each."""
        _time(now)
        if type(batches) is not int or not 1 <= batches <= 10:
            raise ValueError('invalid_cleanup_batches')
        count = 0
        for _ in range(batches):
            with self._transaction(write=True) as c:
                removed = _cleanup(c, now)
            count += removed
            if removed < 100:
                break
        return count
