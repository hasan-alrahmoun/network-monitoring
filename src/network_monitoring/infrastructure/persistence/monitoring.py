"""Fenced ICMP claims and atomic UC-06 history/state/transition/alert writes."""
from contextlib import contextmanager
import re

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError

from network_monitoring.application.monitoring import MonitoringError, ProbeTicket, safe_result
from network_monitoring.domain.availability import evaluate
from .models import devices as d, configurations as c, icmp_monitoring_state as s, icmp_checks, transitions, alerts


def instant(clock):
    now=clock()
    if type(now) is not int or not 0 <= now <= 2**63-1:
        raise MonitoringError('monitoring_clock_invalid')
    return now


class MonitoringRepository:
    def __init__(self,engine):self.engine=engine

    @contextmanager
    def transaction(self):
        try:
            with self.engine.connect().execution_options(sqlite_begin_immediate=True) as connection:
                with connection.begin():yield connection
        except SQLAlchemyError:
            raise MonitoringError('monitoring_storage_unavailable') from None

    def recover(self):
        # Caller must hold the OS ownership lock. No evaluation, history or alert
        # insertion on restart; old claim owners can no longer finalize results.
        with self.transaction() as connection:
            connection.execute(update(s).values(claim_owner=None,next_due_at=0))

    def claim(self,owner,limit,clock,excluded=()):
        if (type(owner) is not str or re.fullmatch('[0-9a-f]{32}',owner) is None or
                type(limit) is not int or not 1 <= limit <= 20 or len(excluded)>20):
            raise MonitoringError('monitoring_claim_invalid')
        result=[]
        with self.transaction() as connection:
            now=instant(clock)
            rows=connection.execute(select(s,d.c.ipv4_address,c.c.icmp_interval_seconds)
                .select_from(s.join(d).join(c,c.c.device_id==d.c.id)).where(
                    d.c.monitoring_enabled==True,d.c.deleted_at.is_(None),c.c.icmp_enabled==True,
                    s.c.claim_owner.is_(None),s.c.next_due_at<=now,
                    or_(s.c.last_checked_at.is_(None),s.c.last_checked_at<now),
                    s.c.device_id.not_in(tuple(excluded)))
                .order_by(s.c.next_due_at,s.c.device_id).limit(limit)).mappings().all()
            for row in rows:
                interval=row['icmp_interval_seconds']
                if type(interval) is not int or not 1 <= interval <= 86400 or now>2**63-1-interval*1_000_000:
                    raise MonitoringError('monitoring_configuration_invalid')
                sequence=row['issued_seq']+1
                connection.execute(update(s).where(s.c.device_id==row['device_id']).values(
                    issued_seq=sequence,claim_owner=owner,next_due_at=now+interval*1_000_000))
                result.append(ProbeTicket(row['device_id'],row['ipv4_address'],row['generation'],sequence,owner,now))
        return result

    @staticmethod
    def _matches(row,ticket):
        return row is not None and row['claim_owner']==ticket.owner and row['issued_seq']==ticket.sequence

    def abandon(self,ticket):
        with self.transaction() as connection:
            connection.execute(update(s).where(s.c.device_id==ticket.device_id,
                s.c.claim_owner==ticket.owner,s.c.issued_seq==ticket.sequence).values(claim_owner=None))

    def complete(self,ticket,result,clock):
        result=safe_result(result)
        accepted=False
        with self.transaction() as connection:
            row=connection.execute(select(s,d.c.ipv4_address,d.c.availability_status,
                d.c.monitoring_enabled,d.c.deleted_at,c.c.icmp_enabled).select_from(
                    s.join(d).outerjoin(c,c.c.device_id==d.c.id)).where(
                        s.c.device_id==ticket.device_id)).mappings().one_or_none()
            if not self._matches(row,ticket):return False
            valid=(row['generation']==ticket.generation and row['ipv4_address']==ticket.address and
                row['monitoring_enabled'] and row['deleted_at'] is None and row['icmp_enabled'] and
                ticket.sequence>row['applied_seq'] and
                (row['last_checked_at'] is None or ticket.checked_at>row['last_checked_at']))
            if not valid:
                connection.execute(update(s).where(s.c.device_id==ticket.device_id).values(claim_owner=None))
                return False
            now=instant(clock)
            if now<ticket.checked_at or (row['last_applied_at'] is not None and now<row['last_applied_at']):
                raise MonitoringError('monitoring_clock_invalid')
            old=row['availability_status']
            decision=evaluate(old,row['consecutive_failures'],result.status.value)
            unresolved=connection.execute(select(alerts).where(alerts.c.device_id==ticket.device_id,
                alerts.c.status.in_({'OPEN','ACKNOWLEDGED'}))).mappings().one_or_none()
            if (old=='DOWN') != (unresolved is not None):
                raise MonitoringError('monitoring_state_alert_inconsistent')
            connection.execute(icmp_checks.insert().values(device_id=ticket.device_id,
                checked_at=ticket.checked_at,outcome=result.status.value,rtt_ms=result.rtt_ms))
            if old!=decision.status:
                transition_id=connection.execute(transitions.insert().values(device_id=ticket.device_id,
                    occurred_at=now,previous_status=old,new_status=decision.status)).inserted_primary_key[0]
                if decision.status=='DOWN':
                    connection.execute(alerts.insert().values(device_id=ticket.device_id,
                        transition_id=transition_id,created_at=now,status='OPEN'))
                elif old=='DOWN':
                    if now<unresolved['created_at'] or (unresolved['acknowledged_at'] is not None and now<unresolved['acknowledged_at']):
                        raise MonitoringError('monitoring_clock_invalid')
                    connection.execute(update(alerts).where(alerts.c.id==unresolved['id']).values(status='RESOLVED',resolved_at=now))
                connection.execute(update(d).where(d.c.id==ticket.device_id).values(availability_status=decision.status))
            connection.execute(update(s).where(s.c.device_id==ticket.device_id).values(
                consecutive_failures=decision.consecutive_failures,applied_seq=ticket.sequence,
                last_checked_at=ticket.checked_at,last_applied_at=now,claim_owner=None))
            accepted=True
        return accepted
