"""PB-09 authenticated alert reads and Administrator acknowledgement."""
from dataclasses import dataclass
from typing import Protocol

from network_monitoring.domain.alerts import ALERT_STATUSES
from .auth_ports import AuthFailure
from .users import UserActor, valid_id


@dataclass(frozen=True)
class AlertDevice:
    name: str
    ipv4_address: int
    deleted_at: int | None


@dataclass(frozen=True)
class Alert:
    id: int
    device_id: int
    transition_id: int
    created_at: int
    status: str
    acknowledged_at: int | None
    acknowledged_by_id: int | None
    resolved_at: int | None
    device: AlertDevice


class AlertStore(Protocol):
    def list_alerts(self, actor, clock, limit, after_id, status): ...
    def detail(self, actor, clock, target_id): ...
    def acknowledge(self, actor, clock, target_id): ...


class AlertManagement:
    def __init__(self, auth, store: AlertStore):
        self.auth, self.store = auth, store

    def actor(self, principal, token, capability):
        self.auth.authorize(principal, capability)
        return UserActor(principal.user_id, self.auth.proofs.digest(token))

    async def list_alerts(self, actor, *, limit=100, after_id=0, status=None):
        if (type(limit) is not int or not 1 <= limit <= 100 or
                (status is not None and (type(status) is not str or status not in ALERT_STATUSES))):
            raise AuthFailure('invalid_alert_input')
        valid_id(after_id, zero=True)
        return await self.auth._db_work(self.store.list_alerts, actor, self.auth._now, limit, after_id, status)

    async def detail(self, actor, target_id):
        valid_id(target_id)
        return await self.auth._db_work(self.store.detail, actor, self.auth._now, target_id)

    async def acknowledge(self, actor, target_id):
        valid_id(target_id)
        return await self.auth._db_work(self.store.acknowledge, actor, self.auth._now, target_id)
