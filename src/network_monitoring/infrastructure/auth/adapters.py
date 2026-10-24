"""Adapters reuse P1 bounded hashing and P2 transactions without policy changes."""
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from network_monitoring.application.auth_ports import Account, AuthFailure, Resolution
from network_monitoring.domain.permissions import Principal
from network_monitoring.infrastructure.persistence.models import users, roles
from network_monitoring.infrastructure.persistence.sessions import (
    SessionRepository, SessionStorageError, SessionCapacityError, IDLE_US,
)
from network_monitoring.infrastructure.security.hash_executor import HashCapacityError, HashExecutionError
from network_monitoring.infrastructure.security.passwords import PasswordServiceError


class PasswordAdapter:
    def __init__(self, passwords, executor):
        self.passwords = passwords
        self.executor = executor

    async def hash(self, password):
        try:
            return await self.executor.run(self.passwords.hash, password)
        except HashCapacityError:
            raise AuthFailure('hash_capacity_unavailable', 1) from None
        except (HashExecutionError, PasswordServiceError):
            raise AuthFailure('hash_unavailable') from None

    async def verify(self, password, encoded, *, enabled):
        try:
            return await self.executor.run(self.passwords.verify, password, encoded, enabled=enabled)
        except HashCapacityError:
            raise AuthFailure('hash_capacity_unavailable', 1) from None
        except (HashExecutionError, PasswordServiceError):
            raise AuthFailure('hash_unavailable') from None


class StoreAdapter:
    def __init__(self, engine):
        self.engine = engine
        self.sessions = SessionRepository(engine)

    @staticmethod
    def _call(operation, *args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except SessionCapacityError:
            raise AuthFailure('session_capacity_unavailable') from None
        except (SessionStorageError, SQLAlchemyError):
            raise AuthFailure('storage_unavailable') from None

    def account(self, username):
        def read():
            with self.engine.begin() as c:
                row = c.execute(select(users.c.id, users.c.password_hash, users.c.enabled).where(
                    users.c.username == username)).one_or_none()
                result = Account(*row) if row else None
            return result
        return self._call(read)

    def insert(self, digest, user_id, expected_hash, now):
        return self._call(self.sessions.insert, digest, user_id, expected_hash, now)

    def resolve(self, digest, now, allowed_roles):
        evaluated = None
        def sample():
            nonlocal evaluated
            evaluated = now() if callable(now) else now
            return evaluated
        touched = self._call(self.sessions.touch, digest, sample, allowed_roles=allowed_roles)
        if touched is not None:
            return Resolution(Principal(*touched))
        # Reuse the transaction sample for diagnosis; never read the clock twice.
        now = evaluated
        # Failure-only diagnosis. This subsequent read can NEVER grant a principal
        # or authenticate from a snapshot; a concurrent change still fails closed.
        def diagnose():
            record = self.sessions.lookup(digest)
            if record is None or record.revoked_at_us is not None:
                return Resolution()
            if now < record.created_at_us or now < record.last_seen_at_us:
                return Resolution(failure='invalid_clock')
            if now >= record.absolute_expires_at_us or now-record.last_seen_at_us >= IDLE_US:
                return Resolution()
            with self.engine.begin() as c:
                role = c.scalar(select(roles.c.name).join(users).where(
                    users.c.id == record.user_id, users.c.enabled == True))
            if role in {'Administrator', 'Viewer'} and role not in allowed_roles:
                return Resolution(failure='access_denied')
            return Resolution()
        return self._call(diagnose)

    def revoke(self, digest, now):
        return self._call(self.sessions.revoke, digest, now)

    def cleanup(self, now, *, batches=10):
        return self._call(self.sessions.cleanup, now, batches=batches)
