"""PB-14 immutable bounded queries and native-lifetime read admission."""
import asyncio
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import Protocol

from .auth_ports import AuthFailure
from .users import UserActor, valid_id
from network_monitoring.domain.permissions import Capability


@dataclass(frozen=True)
class ReadQuery:
    from_us: int | None = None
    to_us: int | None = None
    limit: int = 100
    cursor_time: int | None = None
    cursor_id: int | None = None
    after_if_index: int = 0
    source_address: str | None = None
    device_id: int | None = None
    association: str = 'any'
    severity: int | str | None = None
    parse_status: str | None = None

    def validate(self, kind):
        def invalid(): raise AuthFailure('invalid_read_input')
        if type(self.limit) is not int or not 1 <= self.limit <= 100: invalid()
        if type(self.after_if_index) is not int or not 0 <= self.after_if_index <= 2147483647: invalid()
        if kind in {'history', 'collections', 'events'}:
            valid_id(self.from_us, zero=True); valid_id(self.to_us, zero=True)
            window = 86400000000 if kind == 'events' else 604800000000
            if not 0 <= self.to_us-self.from_us <= window: invalid()
        if (self.cursor_time is None) != (self.cursor_id is None): invalid()
        if self.cursor_time is not None:
            valid_id(self.cursor_time, zero=True); valid_id(self.cursor_id)
            if self.from_us is None or not self.from_us <= self.cursor_time <= self.to_us: invalid()
        if self.device_id is not None: valid_id(self.device_id)
        if self.association not in {'any', 'linked', 'unlinked'}: invalid()
        if self.device_id is not None and self.association == 'unlinked': invalid()
        if self.severity is not None and self.severity != 'unknown':
            if type(self.severity) is not int or not 0 <= self.severity <= 7: invalid()
        if self.parse_status is not None and self.parse_status not in {'SUCCESS', 'FAILED', 'UNKNOWN'}: invalid()
        if self.source_address is not None:
            try:
                if str(IPv4Address(self.source_address)) != self.source_address: invalid()
            except (ValueError, TypeError): invalid()
        return self


class ReadStore(Protocol):
    def retrieve(self, actor, clock, kind, device_id, interface_id, event_id, query): ...


class TelemetryReads:
    CAPACITY = 4

    def __init__(self, auth, snmp: ReadStore, syslog: ReadStore):
        self.auth, self.snmp, self.syslog = auth, snmp, syslog
        self.active = 0  # Accessed only on the application's event loop.
        self.pending = set()

    def actor(self, principal, token):
        self.auth.authorize(principal, Capability.READ_BUSINESS)
        return UserActor(principal.user_id, self.auth.proofs.digest(token))

    async def retrieve(self, actor, kind, *, device_id=None, interface_id=None, event_id=None, query=None):
        for value in (device_id, interface_id, event_id):
            if value is not None: valid_id(value)
        query = (query or ReadQuery()).validate(kind)
        if self.active >= self.CAPACITY: raise AuthFailure('storage_unavailable')
        self.active += 1
        store = self.syslog if kind in {'events', 'event'} else self.snmp
        # Shield the executor caller itself: its completion follows real native
        # cleanup even when the HTTP caller is cancelled before submission.
        async def perform():
            try:
                return await self.auth._db_work(store.retrieve, actor, self.auth._now,
                    kind, device_id, interface_id, event_id, query)
            finally:
                self.active -= 1
        try:
            task = asyncio.create_task(perform())
        except BaseException:
            self.active -= 1
            raise
        self.pending.add(task)
        def complete(done):
            self.pending.discard(done)
            if not done.cancelled(): done.exception()  # Consume abandoned errors.
        task.add_done_callback(complete)
        return await asyncio.shield(task)
