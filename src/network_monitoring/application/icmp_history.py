"""PB-10 read contracts and bounded, device/time-scoped retrieval."""
from dataclasses import dataclass
from typing import Protocol

from network_monitoring.domain.permissions import Capability
from .auth_ports import AuthFailure
from .users import UserActor, valid_id


@dataclass(frozen=True)
class HistoryQuery:
    from_us: int
    to_us: int
    limit: int = 100
    after_checked_at: int | None = None
    after_id: int | None = None

    def __post_init__(self):
        valid_id(self.from_us, zero=True)
        valid_id(self.to_us, zero=True)
        if (self.from_us > self.to_us or type(self.limit) is not int or not 1 <= self.limit <= 100 or
                (self.after_checked_at is None) != (self.after_id is None)):
            raise AuthFailure('invalid_history_input')
        if self.after_checked_at is not None:
            valid_id(self.after_checked_at, zero=True)
            valid_id(self.after_id)
            if not self.from_us <= self.after_checked_at <= self.to_us:
                raise AuthFailure('invalid_history_input')


@dataclass(frozen=True)
class HistoryDevice:
    id: int
    name: str
    ipv4_address: int
    deleted_at: int | None


@dataclass(frozen=True)
class HistoryCheck:
    id: int
    device_id: int
    checked_at: int
    outcome: str
    rtt_ms: float | None


@dataclass(frozen=True)
class HistoryCursor:
    after_checked_at: int
    after_id: int


@dataclass(frozen=True)
class HistoryPage:
    device: HistoryDevice
    from_us: int
    to_us: int
    checks: list[HistoryCheck]
    next_cursor: HistoryCursor | None


class HistoryStore(Protocol):
    def retrieve(self, actor, clock, device_id, query): ...


class IcmpHistory:
    def __init__(self, auth, store: HistoryStore):
        self.auth, self.store = auth, store

    def actor(self, principal, token):
        self.auth.authorize(principal, Capability.READ_BUSINESS)
        return UserActor(principal.user_id, self.auth.proofs.digest(token))

    async def retrieve(self, actor, device_id, *, from_us, to_us, limit=100,
                       after_checked_at=None, after_id=None):
        valid_id(device_id)
        query = HistoryQuery(from_us, to_us, limit, after_checked_at, after_id)
        return await self.auth._db_work(self.store.retrieve, actor, self.auth._now, device_id, query)
