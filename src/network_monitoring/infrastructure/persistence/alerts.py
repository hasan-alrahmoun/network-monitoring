"""Stable historical reads and transaction-local acknowledgement authority."""
from contextlib import contextmanager

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

from network_monitoring.application.alerts import Alert, AlertDevice
from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.domain.alerts import acknowledgement_time, AlertConflict, AlertTimeError
from network_monitoring.domain.permissions import Capability, roles_for
from network_monitoring.infrastructure.auth.authorization import authorize_session
from .models import alerts, devices


class AlertRepository:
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
        return select(alerts.c.id, alerts.c.device_id, alerts.c.transition_id,
            alerts.c.created_at, alerts.c.status, alerts.c.acknowledged_at,
            alerts.c.acknowledged_by_id, alerts.c.resolved_at,
            devices.c.name, devices.c.ipv4_address, devices.c.deleted_at).select_from(
                alerts.join(devices, alerts.c.device_id == devices.c.id))

    @staticmethod
    def _record(row):
        return Alert(*row[:8], AlertDevice(*row[8:]))

    def _view(self, c, target_id):
        row = c.execute(self._select().where(alerts.c.id == target_id)).one_or_none()
        if row is None:
            raise AuthFailure('alert_not_found')
        return self._record(row)

    def list_alerts(self, actor, clock, limit, after_id, status):
        with self._transaction(actor, clock) as (c, _):
            statement = self._select().where(alerts.c.id > after_id)
            if status is not None:
                statement = statement.where(alerts.c.status == status)
            rows = c.execute(statement.order_by(alerts.c.id).limit(limit+1)).all()
            result = [self._record(row) for row in rows[:limit]]
            next_id = result[-1].id if len(rows) > limit else None
        return result, next_id

    def detail(self, actor, clock, target_id):
        with self._transaction(actor, clock) as (c, _):
            result = self._view(c, target_id)
        return result

    def acknowledge(self, actor, clock, target_id):
        with self._transaction(actor, clock, write=True) as (c, now):
            current = self._view(c, target_id)
            try:
                stamp = acknowledgement_time(current.status, current.created_at, now)
            except AlertConflict:
                raise AuthFailure('alert_conflict') from None
            except AlertTimeError:
                raise AuthFailure('invalid_clock') from None
            changed = c.execute(update(alerts).where(alerts.c.id == target_id,
                alerts.c.status == 'OPEN').values(status='ACKNOWLEDGED',
                    acknowledged_at=stamp, acknowledged_by_id=actor.user_id))
            if changed.rowcount != 1:
                raise AuthFailure('alert_conflict')
            result = self._view(c, target_id)
        return result
