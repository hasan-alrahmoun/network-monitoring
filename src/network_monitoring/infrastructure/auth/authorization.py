"""Transaction-local account/session authorization shared by business stores."""
import re

from sqlalchemy import select

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.application.users import UserActor
from network_monitoring.infrastructure.persistence.models import auth_sessions as sessions, roles, users
from network_monitoring.infrastructure.persistence.sessions import IDLE_US


def authorize_session(c, actor, clock, allowed_roles):
    # Call after BEGIN (IMMEDIATE for writes), never rely on a stale HTTP grant.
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
        roles.c.name.in_(allowed_roles), sessions.c.token_digest == actor.session_digest,
        sessions.c.revoked_at_us.is_(None), sessions.c.created_at_us <= now,
        sessions.c.last_seen_at_us <= now, sessions.c.last_seen_at_us > now-IDLE_US,
        sessions.c.absolute_expires_at_us > now))
    if authorized is None:
        raise AuthFailure('access_denied')
    return now
