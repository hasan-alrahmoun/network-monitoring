"""PB-13 bounded, transaction-authorized monitoring projections."""
from ipaddress import IPv4Address

from sqlalchemy import select, func, or_, String, cast
from sqlalchemy.exc import SQLAlchemyError

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.domain.permissions import Capability, roles_for
from network_monitoring.infrastructure.auth.authorization import authorize_session
from .models import devices as d, configurations as cfg, icmp_checks as checks, alerts as a


class WorkspaceRepository:
    def __init__(self, engine):
        self.engine = engine

    @staticmethod
    def device_query():
        latest = lambda column: select(column).where(checks.c.device_id == d.c.id).order_by(
            checks.c.checked_at.desc(), checks.c.id.desc()).limit(1).correlate(d).scalar_subquery()
        success = select(func.max(checks.c.checked_at)).where(
            checks.c.device_id == d.c.id, checks.c.outcome == 'SUCCESS').correlate(d).scalar_subquery()
        return select(d.c.id, d.c.name, d.c.ipv4_address, d.c.availability_status,
            d.c.monitoring_enabled, cfg.c.icmp_enabled, cfg.c.icmp_interval_seconds,
            latest(checks.c.checked_at).label('last_attempt_us'),
            latest(checks.c.outcome).label('last_outcome'),
            latest(checks.c.rtt_ms).label('rtt_ms'), success.label('last_success_us')
        ).select_from(d.outerjoin(cfg)).where(d.c.deleted_at.is_(None))

    @staticmethod
    def public(row, now):
        value = dict(row._mapping)
        value['ipv4_address'] = str(IPv4Address(value['ipv4_address']))
        threshold = max(60, 3 * value['icmp_interval_seconds']) if value['icmp_interval_seconds'] else None
        value['stale_after_seconds'] = threshold
        attempt = value['last_attempt_us']
        value['freshness'] = ('unconfigured' if value['icmp_enabled'] is None else
            'disabled' if not value['monitoring_enabled'] or not value['icmp_enabled'] else
            'never' if attempt is None else
            'clock_ahead' if attempt > now else
            'stale' if now - attempt > threshold * 1_000_000 else 'fresh')
        return value

    def retrieve(self, actor, clock, *, limit=50, after_id=0, query='', device_id=None,
                 alert_after_id=0):
        try:
            with self.engine.begin() as c:
                now = authorize_session(c, actor, clock, roles_for(Capability.READ_BUSINESS))
                statement = self.device_query()
                counts = dict(c.execute(select(d.c.availability_status, func.count()).where(
                    d.c.deleted_at.is_(None)).group_by(d.c.availability_status)).all())
                # Detail requests aggregate only the requested device, using the device/time index.
                rtt_statement = statement.where(d.c.id == device_id) if device_id is not None else statement
                latest = rtt_statement.subquery()
                rtt = c.execute(select(func.avg(latest.c.rtt_ms), func.count(latest.c.rtt_ms))).one()
                if device_id is not None:
                    statement = statement.where(d.c.id == device_id)
                if query:
                    # Exact literal substring matching; SQL wildcard input has no special meaning.
                    q = query.lower()
                    matched = or_(func.instr(func.lower(d.c.name), q) > 0,
                        func.instr(func.lower(d.c.availability_status), q) > 0)
                    try:
                        address = int(IPv4Address(query))
                        matched = or_(matched, d.c.ipv4_address == address)
                    except ValueError:
                        pass
                    statement = statement.where(matched)
                filtered = c.scalar(select(func.count()).select_from(statement.subquery()))
                rows = c.execute(statement.where(d.c.id > after_id).order_by(d.c.id).limit(limit + 1)).all()
                if device_id is not None and not rows:
                    raise AuthFailure('device_not_found')
                alert_counts = dict(c.execute(select(a.c.status, func.count()).group_by(a.c.status)).all())
                alert_rows = c.execute(select(a.c.id, a.c.device_id, d.c.name, d.c.deleted_at, a.c.status,
                    a.c.created_at, a.c.acknowledged_at).join(d, d.c.id == a.c.device_id).where(
                    a.c.resolved_at.is_(None), a.c.id > alert_after_id).order_by(a.c.id).limit(limit + 1)).all()
                return dict(snapshot_us=now, total_registered=sum(counts.values()),
                    distribution={s: counts.get(s, 0) for s in ('UP', 'DOWN', 'UNKNOWN')},
                    alerts={s: alert_counts.get(s, 0) for s in ('OPEN', 'ACKNOWLEDGED', 'RESOLVED')},
                    rtt_scope='device' if device_id is not None else 'fleet',
                    latest_successful_rtt_mean_ms=rtt[0], latest_successful_rtt_count=rtt[1],
                    filtered_count=filtered, devices=[self.public(row, now) for row in rows[:limit]],
                    next_after_id=rows[limit-1].id if len(rows) > limit else None,
                    unresolved_alerts=[dict(row._mapping) for row in alert_rows[:limit]],
                    next_alert_after_id=alert_rows[limit-1].id if len(alert_rows) > limit else None)
        except SQLAlchemyError:
            raise AuthFailure('storage_unavailable') from None
