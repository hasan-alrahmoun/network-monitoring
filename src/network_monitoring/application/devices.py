"""Device/configuration use cases. Persistence only; no scheduler or probes."""
from dataclasses import dataclass
from ipaddress import IPv4Address
import unicodedata
from uuid import UUID
from typing import Protocol

from network_monitoring.domain.permissions import Capability
from .auth_ports import AuthFailure
from .users import UserActor, valid_id

MAX_INTERVAL_SECONDS = 86400  # MVP validation bound, not a scheduling policy.
DEVICE_FIELDS = frozenset({'name', 'ipv4_address', 'monitoring_enabled'})
MONITORING_FIELDS = frozenset({'icmp_enabled', 'snmp_enabled', 'icmp_interval_seconds',
                             'snmp_interval_seconds', 'snmp_community_reference'})
CREATE_REQUIRED = DEVICE_FIELDS | (MONITORING_FIELDS - {'snmp_community_reference'})


@dataclass(frozen=True)
class MonitoringConfiguration:
    icmp_enabled: bool
    snmp_enabled: bool
    icmp_interval_seconds: int
    snmp_interval_seconds: int
    snmp_community_reference: str | None


@dataclass(frozen=True)
class Device:
    id: int
    name: str
    ipv4_address: int
    availability_status: str
    monitoring_enabled: bool
    monitoring: MonitoringConfiguration


class DeviceStore(Protocol):
    def list_devices(self, actor, clock, limit, after_id): ...
    def detail(self, actor, clock, target_id): ...
    def create(self, actor, clock, values): ...
    def update(self, actor, clock, target_id, values): ...
    def update_monitoring(self, actor, clock, target_id, values): ...
    def delete(self, actor, clock, target_id): ...


def invalid():
    raise AuthFailure('invalid_device_input')


def validated(values, required, allowed):
    if type(values) is not dict or not required <= values.keys() or values.keys() - allowed:
        invalid()
    result = dict(values)
    for key, value in values.items():
        if key == 'name':
            if (type(value) is not str or not 1 <= len(value) <= 128 or value.strip() != value or
                    any(unicodedata.category(c).startswith('C') for c in value)):
                invalid()
            try:
                if len(value.encode('utf-8')) > 512:
                    invalid()
            except UnicodeError:
                invalid()
        elif key == 'ipv4_address':
            if type(value) is not str:
                invalid()
            try:
                address = IPv4Address(value)
                if str(address) != value:
                    invalid()
                result[key] = int(address)
            except ValueError:
                raise AuthFailure('invalid_device_input') from None
        elif key in {'monitoring_enabled', 'icmp_enabled', 'snmp_enabled'}:
            if type(value) is not bool:
                invalid()
        elif key in {'icmp_interval_seconds', 'snmp_interval_seconds'}:
            if type(value) is not int or not 1 <= value <= MAX_INTERVAL_SECONDS:
                invalid()
        elif key == 'snmp_community_reference' and value is not None:
            # An opaque identifier, never a plaintext community or environment value.
            if type(value) is not str or not value.startswith('snmp-ref:') or len(value) != 45:
                invalid()
            try:
                if str(UUID(value[9:])) != value[9:]:
                    invalid()
            except ValueError:
                raise AuthFailure('invalid_device_input') from None
    return result


class DeviceManagement:
    def __init__(self, auth, store: DeviceStore):
        self.auth, self.store = auth, store

    def actor(self, principal, token, capability):
        self.auth.authorize(principal, capability)
        return UserActor(principal.user_id, self.auth.proofs.digest(token))

    async def list_devices(self, actor, *, limit=100, after_id=0):
        if type(limit) is not int or not 1 <= limit <= 100:
            invalid()
        valid_id(after_id, zero=True)
        return await self.auth._db_work(self.store.list_devices, actor, self.auth._now, limit, after_id)

    async def detail(self, actor, target_id):
        valid_id(target_id)
        return await self.auth._db_work(self.store.detail, actor, self.auth._now, target_id)

    async def create(self, actor, values):
        values = validated(values, CREATE_REQUIRED, DEVICE_FIELDS | MONITORING_FIELDS)
        values.setdefault('snmp_community_reference', None)
        return await self.auth._db_work(self.store.create, actor, self.auth._now, values)

    async def update(self, actor, target_id, values):
        valid_id(target_id)
        values = validated(values, frozenset(), DEVICE_FIELDS)
        return await self.auth._db_work(self.store.update, actor, self.auth._now, target_id, values)

    async def update_monitoring(self, actor, target_id, values):
        valid_id(target_id)
        values = validated(values, frozenset(), MONITORING_FIELDS)
        return await self.auth._db_work(self.store.update_monitoring, actor, self.auth._now, target_id, values)

    async def delete(self, actor, target_id):
        valid_id(target_id)
        return await self.auth._db_work(self.store.delete, actor, self.auth._now, target_id)
