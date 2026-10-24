"""Administrator user-management use cases and bounded input contracts."""
from dataclasses import dataclass
import json
from typing import Protocol

from network_monitoring.domain.permissions import Capability
from .auth_ports import AuthFailure
from .security import CredentialInputError, validate_password, validate_username

ROLES = frozenset({'Administrator', 'Viewer'})
MAX_ID = 2**63 - 1
MAX_PAGE_SIZE = 100


@dataclass(frozen=True, repr=False)
class UserActor:
    user_id: int
    session_digest: str


@dataclass(frozen=True, repr=False)
class UserAccount:
    id: int
    username: str
    role: str
    enabled: bool


class UserStore(Protocol):
    def list_users(self, actor, clock, limit, after_id): ...
    def create(self, actor, clock, username, encoded, role): ...
    def change_role(self, actor, clock, target_id, role): ...
    def disable(self, actor, clock, target_id): ...
    def reset_password(self, actor, clock, target_id, encoded): ...


def valid_id(value, *, zero=False):
    if type(value) is not int or not (0 if zero else 1) <= value <= MAX_ID:
        raise AuthFailure('invalid_user_input')
    return value


def valid_role(value):
    if type(value) is not str or value not in ROLES:
        raise AuthFailure('invalid_user_input')
    return value


def parse_user_input(chunks, fields, *, optional=()):
    """Shared bounded JSON object; required/optional fields, no secret errors."""
    body = bytearray()
    for count, chunk in enumerate(chunks, 1):
        if count > 4096 or type(chunk) is not bytes:
            raise AuthFailure('invalid_user_input')
        if len(chunk) > 4096 - len(body):
            raise AuthFailure('credential_body_too_large')
        body.extend(chunk)

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate_field')
            result[key] = value
        return result

    def invalid_constant(_):
        raise ValueError('invalid_json_constant')

    try:
        obj = json.loads(body.decode('utf-8'), object_pairs_hook=unique,
                         parse_constant=invalid_constant)
    except (UnicodeError, ValueError, RecursionError):
        raise AuthFailure('invalid_user_input') from None
    if (type(obj) is not dict or not set(fields) <= set(obj) or
            set(obj) - (set(fields) | set(optional))):
        raise AuthFailure('invalid_user_input')
    return obj


class UserManagement:
    def __init__(self, auth, store: UserStore):
        self.auth, self.store = auth, store

    def actor(self, principal, token):
        self.auth.authorize(principal, Capability.MANAGE_USERS)
        return UserActor(principal.user_id, self.auth.proofs.digest(token))

    async def list_users(self, actor, *, limit=100, after_id=0):
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
            raise AuthFailure('invalid_user_input')
        valid_id(after_id, zero=True)
        return await self.auth._db_work(self.store.list_users, actor, self.auth._now, limit, after_id)

    async def create(self, actor, username, password, role):
        try:
            validate_username(username)
            validate_password(password, new=True)
        except CredentialInputError:
            raise AuthFailure('invalid_user_input') from None
        valid_role(role)
        # Native hashing is bounded by the same two-job executor as login and
        # finishes before admission to a SQLite writer transaction.
        encoded = await self.auth.passwords.hash(password)
        return await self.auth._db_work(self.store.create, actor, self.auth._now, username, encoded, role)

    async def change_role(self, actor, target_id, role):
        valid_id(target_id)
        valid_role(role)
        return await self.auth._db_work(self.store.change_role, actor, self.auth._now, target_id, role)

    async def disable(self, actor, target_id):
        valid_id(target_id)
        return await self.auth._db_work(self.store.disable, actor, self.auth._now, target_id)

    async def reset_password(self, actor, target_id, password):
        valid_id(target_id)
        try:
            validate_password(password, new=True)
        except CredentialInputError:
            raise AuthFailure('invalid_user_input') from None
        encoded = await self.auth.passwords.hash(password)
        return await self.auth._db_work(self.store.reset_password, actor, self.auth._now, target_id, encoded)
