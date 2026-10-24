"""PB-10 point-in-time authorized reads; no business writes or active-device filter."""
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import SQLAlchemyError

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.application.icmp_history import HistoryCheck, HistoryCursor, HistoryDevice, HistoryPage
from network_monitoring.domain.permissions import Capability, roles_for
from network_monitoring.infrastructure.auth.authorization import authorize_session
from .models import devices, icmp_checks


class IcmpHistoryRepository:
    def __init__(self, engine):
        self.engine = engine

    def retrieve(self, actor, clock, device_id, query):
        try:
            with self.engine.begin() as c:
                authorize_session(c, actor, clock, roles_for(Capability.READ_BUSINESS))
                row = c.execute(select(devices.c.id, devices.c.name, devices.c.ipv4_address,
                    devices.c.deleted_at).where(devices.c.id == device_id)).one_or_none()
                if row is None:
                    raise AuthFailure('device_not_found')
                device = HistoryDevice(*row)
                statement = select(icmp_checks.c.id, icmp_checks.c.device_id,
                    icmp_checks.c.checked_at, icmp_checks.c.outcome, icmp_checks.c.rtt_ms).where(
                        icmp_checks.c.device_id == device_id, icmp_checks.c.checked_at >= query.from_us,
                        icmp_checks.c.checked_at <= query.to_us)
                if query.after_checked_at is not None:
                    statement = statement.where(or_(icmp_checks.c.checked_at > query.after_checked_at,
                        and_(icmp_checks.c.checked_at == query.after_checked_at, icmp_checks.c.id > query.after_id)))
                rows = c.execute(statement.order_by(icmp_checks.c.checked_at, icmp_checks.c.id)
                    .limit(query.limit+1)).all()
                checks = [HistoryCheck(*row) for row in rows[:query.limit]]
                cursor = HistoryCursor(checks[-1].checked_at, checks[-1].id) if len(rows) > query.limit else None
                page = HistoryPage(device, query.from_us, query.to_us, checks, cursor)
            return page
        except SQLAlchemyError:
            raise AuthFailure('storage_unavailable') from None
