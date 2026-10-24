"""Atomic user administration on the unchanged revision 0002 schema."""
from contextlib import contextmanager
import re

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.application.users import UserAccount, UserActor, valid_role
from .models import auth_sessions as sessions, roles, users
from .sessions import IDLE_US


class UserRepository:
    def __init__(self, engine):
        self.engine = engine

    @contextmanager
    def _transaction(self, *, write=False):
        try:
            with self.engine.connect() as c:
                if write:
                    c = c.execution_options(sqlite_begin_immediate=True)
                with c.begin():
                    yield c
        except SQLAlchemyError:
            raise AuthFailure('storage_unavailable') from None

    @staticmethod
    def _authorize(c, actor, clock):
        # Revalidate the account AND bound session in the transaction that will
        # commit the mutation. A stale HTTP principal alone never grants a write.
        if (type(actor) is not UserActor or type(actor.user_id) is not int or
                type(actor.session_digest) is not str or
                re.fullmatch('[0-9a-f]{64}', actor.session_digest) is None):
            raise AuthFailure('access_denied')
        now = clock()
        if type(now) is not int or not 0 <= now <= 2**63-1:
            raise AuthFailure('invalid_clock')
        authorized = c.scalar(select(users.c.id).join(roles).join(
            sessions, sessions.c.user_id == users.c.id).where(
            users.c.id == actor.user_id, users.c.enabled == True,
            roles.c.name == 'Administrator', sessions.c.token_digest == actor.session_digest,
            sessions.c.revoked_at_us.is_(None), sessions.c.created_at_us <= now,
            sessions.c.last_seen_at_us <= now, sessions.c.last_seen_at_us > now-IDLE_US,
            sessions.c.absolute_expires_at_us > now))
        if authorized is None:
            raise AuthFailure('access_denied')
        return now

    @staticmethod
    def _view(c, user_id):
        row = c.execute(select(users.c.id, users.c.username, roles.c.name, users.c.enabled)
                        .join(roles).where(users.c.id == user_id)).one_or_none()
        if row is None:
            raise AuthFailure('user_not_found')
        return UserAccount(*row)

    @staticmethod
    def _role_id(c, role):
        valid_role(role)
        role_id = c.scalar(select(roles.c.id).where(roles.c.name == role))
        if role_id is None:
            raise AuthFailure('storage_unavailable')
        return role_id

    @staticmethod
    def _protect_last_admin(c, target):
        if target.enabled and target.role == 'Administrator':
            count = c.scalar(select(func.count()).select_from(users.join(roles)).where(
                users.c.enabled == True, roles.c.name == 'Administrator'))
            if count <= 1:
                raise AuthFailure('last_administrator')

    @staticmethod
    def _revoke(c, target_id, now):
        # Revoke all unrevoked sessions, including expired ones; retain records
        # and never alter an already terminal row. Clock rollback fails the
        # entire account/session transaction, rather than clamping timestamps.
        pending = (sessions.c.user_id == target_id, sessions.c.revoked_at_us.is_(None))
        created, seen = c.execute(select(func.max(sessions.c.created_at_us),
            func.max(sessions.c.last_seen_at_us)).where(*pending)).one()
        if created is not None and (created > now or seen > now):
            raise AuthFailure('invalid_clock')
        c.execute(update(sessions).where(*pending).values(revoked_at_us=now))

    def list_users(self, actor, clock, limit, after_id):
        with self._transaction() as c:
            self._authorize(c, actor, clock)
            rows = c.execute(select(users.c.id, users.c.username, roles.c.name, users.c.enabled)
                .join(roles).where(users.c.id > after_id).order_by(users.c.id).limit(limit+1)).all()
            result = [UserAccount(*row) for row in rows[:limit]]
            next_id = result[-1].id if len(rows) > limit else None
        return result, next_id

    def create(self, actor, clock, username, encoded, role):
        with self._transaction(write=True) as c:
            self._authorize(c, actor, clock)
            if c.scalar(select(users.c.id).where(users.c.username == username)) is not None:
                raise AuthFailure('user_conflict')
            role_id = self._role_id(c, role)
            target_id = c.execute(users.insert().values(username=username, password_hash=encoded,
                role_id=role_id, enabled=True)).inserted_primary_key[0]
            result = self._view(c, target_id)
        return result

    def change_role(self, actor, clock, target_id, role):
        with self._transaction(write=True) as c:
            now = self._authorize(c, actor, clock)
            target = self._view(c, target_id)
            role_id = self._role_id(c, role)
            if target.role != role:
                self._protect_last_admin(c, target)
                c.execute(update(users).where(users.c.id == target_id).values(role_id=role_id))
                self._revoke(c, target_id, now)
            result = self._view(c, target_id)
        return result

    def disable(self, actor, clock, target_id):
        with self._transaction(write=True) as c:
            now = self._authorize(c, actor, clock)
            target = self._view(c, target_id)
            self._protect_last_admin(c, target)
            c.execute(update(users).where(users.c.id == target_id).values(enabled=False))
            self._revoke(c, target_id, now)
            result = self._view(c, target_id)
        return result

    def reset_password(self, actor, clock, target_id, encoded):
        with self._transaction(write=True) as c:
            now = self._authorize(c, actor, clock)
            self._view(c, target_id)
            c.execute(update(users).where(users.c.id == target_id).values(password_hash=encoded))
            self._revoke(c, target_id, now)
            result = self._view(c, target_id)
        return result
