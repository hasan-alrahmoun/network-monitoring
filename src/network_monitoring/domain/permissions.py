"""Explicit capability policy; no framework or persistence dependencies."""
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType


class Capability(Enum):
    READ_BUSINESS = 'read_business'
    MANAGE_BUSINESS = 'manage_business'
    MANAGE_USERS = 'manage_users'
    MANAGE_OWN_SESSION = 'manage_own_session'


POLICY = MappingProxyType({
    'Administrator': frozenset({Capability.READ_BUSINESS, Capability.MANAGE_BUSINESS,
                                Capability.MANAGE_OWN_SESSION, Capability.MANAGE_USERS}),
    'Viewer': frozenset({Capability.READ_BUSINESS, Capability.MANAGE_OWN_SESSION}),
})


@dataclass(frozen=True)
class Principal:
    user_id: int
    role: str
    enabled: bool = True


def roles_for(capability):
    if type(capability) is not Capability:
        return frozenset()
    return frozenset(role for role, grants in POLICY.items() if capability in grants)


def permits(principal, capability):
    return (isinstance(principal, Principal) and type(principal.user_id) is int
            and principal.enabled is True
            and isinstance(principal.role, str) and principal.role in roles_for(capability))
