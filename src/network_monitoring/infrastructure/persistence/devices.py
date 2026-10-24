"""Atomic device/configuration writes and history-preserving soft deletion."""
from contextlib import contextmanager

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.application.devices import Device, MonitoringConfiguration, DEVICE_FIELDS, MONITORING_FIELDS, validated
from network_monitoring.domain.permissions import Capability, roles_for
from network_monitoring.infrastructure.auth.authorization import authorize_session
from .models import devices, configurations


class DeviceRepository:
    def __init__(self, engine):
        self.engine = engine

    @contextmanager
    def _transaction(self, actor, clock, *, write=False):
        try:
            with self.engine.connect() as c:
                if write:
                    c = c.execution_options(sqlite_begin_immediate=True)
                with c.begin():
                    now = authorize_session(c, actor, clock, roles_for(
                        Capability.MANAGE_BUSINESS if write else Capability.READ_BUSINESS))
                    yield c, now
        except SQLAlchemyError:
            raise AuthFailure('storage_unavailable') from None

    @staticmethod
    def _select():
        # Explicit columns only; never read secret/authentication fields.
        return select(devices.c.id, devices.c.name, devices.c.ipv4_address,
            devices.c.availability_status, devices.c.monitoring_enabled,
            configurations.c.icmp_enabled, configurations.c.snmp_enabled,
            configurations.c.icmp_interval_seconds, configurations.c.snmp_interval_seconds,
            configurations.c.snmp_community_reference).select_from(devices.outerjoin(configurations))

    @staticmethod
    def _record(row):
        if row.icmp_interval_seconds is None:
            # An externally-created device without required configuration fails
            # safely rather than inventing polling intervals or omitting it silently.
            raise AuthFailure('storage_unavailable')
        try:
            validated({'snmp_community_reference': row.snmp_community_reference}, frozenset(), MONITORING_FIELDS)
        except AuthFailure:
            # Never return a legacy/out-of-band plaintext value as a reference.
            raise AuthFailure('storage_unavailable') from None
        return Device(*row[:5], MonitoringConfiguration(*row[5:]))

    def _view(self, c, target_id):
        row = c.execute(self._select().where(devices.c.id == target_id,
                                            devices.c.deleted_at.is_(None))).one_or_none()
        if row is None:
            raise AuthFailure('device_not_found')
        return self._record(row)

    @staticmethod
    def _unique_ip(c, address, *, excluding=None):
        statement = select(devices.c.id).where(devices.c.ipv4_address == address,
                                               devices.c.deleted_at.is_(None))
        if excluding is not None:
            statement = statement.where(devices.c.id != excluding)
        # Under BEGIN IMMEDIATE, all SQLite writers serialize through this check.
        # The existing unique-active index remains the final storage constraint.
        if c.scalar(statement) is not None:
            raise AuthFailure('device_conflict')

    def list_devices(self, actor, clock, limit, after_id):
        with self._transaction(actor, clock) as (c, _):
            rows = c.execute(self._select().where(devices.c.deleted_at.is_(None),
                devices.c.id > after_id).order_by(devices.c.id).limit(limit+1)).all()
            result = [self._record(row) for row in rows[:limit]]
            next_id = result[-1].id if len(rows) > limit else None
        return result, next_id

    def detail(self, actor, clock, target_id):
        with self._transaction(actor, clock) as (c, _):
            result = self._view(c, target_id)
        return result

    def create(self, actor, clock, values):
        with self._transaction(actor, clock, write=True) as (c, _):
            self._unique_ip(c, values['ipv4_address'])
            target_id = c.execute(devices.insert().values(
                **{k: values[k] for k in DEVICE_FIELDS}, availability_status='UNKNOWN')).inserted_primary_key[0]
            c.execute(configurations.insert().values(device_id=target_id,
                **{k: values[k] for k in MONITORING_FIELDS}))
            result = self._view(c, target_id)
        return result

    def update(self, actor, clock, target_id, values):
        with self._transaction(actor, clock, write=True) as (c, _):
            self._view(c, target_id)
            if 'ipv4_address' in values:
                self._unique_ip(c, values['ipv4_address'], excluding=target_id)
            if values:
                c.execute(update(devices).where(devices.c.id == target_id).values(**values))
            result = self._view(c, target_id)
        return result

    def update_monitoring(self, actor, clock, target_id, values):
        with self._transaction(actor, clock, write=True) as (c, _):
            self._view(c, target_id)
            if values:
                c.execute(update(configurations).where(configurations.c.device_id == target_id).values(**values))
            result = self._view(c, target_id)
        return result

    def delete(self, actor, clock, target_id):
        with self._transaction(actor, clock, write=True) as (c, now):
            row = c.execute(select(devices.c.deleted_at).where(devices.c.id == target_id)).one_or_none()
            if row is None:
                raise AuthFailure('device_not_found')
            if row.deleted_at is None:
                c.execute(update(devices).where(devices.c.id == target_id).values(
                    deleted_at=now, monitoring_enabled=False))
        return target_id
