"""Independent fenced SNMP history; no writes to ICMP/state/alerts."""
from collections import Counter
from sqlalchemy import select, update, or_
from network_monitoring.application.monitoring import MonitoringError
from network_monitoring.application.snmp_monitoring import SnmpTicket
from network_monitoring.application.snmp import SnmpStatus
from .monitoring import MonitoringRepository, instant
from .models import devices as d, configurations as c, snmp_monitoring_state as s, snmp_collections, interfaces, metrics


class SnmpRepository(MonitoringRepository):
    def __init__(self, engine, vault=None):
        super().__init__(engine)
        self.vault = vault

    def recover(self):
        with self.transaction() as conn:
            conn.execute(update(s).values(claim_owner=None, next_due_at=0, inventory_valid=False, generation=s.c.generation+1))

    def claim(self, owner, limit, clock, excluded=()):
        if self.vault is not None and not self.vault.unchanged():
            raise MonitoringError('snmp_vault_unavailable')
        import re
        if (type(owner) is not str or re.fullmatch('[0-9a-f]{32}', owner) is None or
                type(limit) is not int or not 1 <= limit <= 5 or len(excluded) > 5):
            raise MonitoringError('snmp_claim_invalid')
        tickets = []
        with self.transaction() as conn:
            now = instant(clock)
            rows = conn.execute(select(s, d.c.ipv4_address, c.c.snmp_interval_seconds, c.c.snmp_community_reference)
                .select_from(s.join(d).join(c, c.c.device_id == d.c.id)).where(
                    d.c.monitoring_enabled == True, d.c.deleted_at.is_(None), c.c.snmp_enabled == True,
                    s.c.claim_owner.is_(None), s.c.next_due_at <= now,
                    or_(s.c.last_checked_at.is_(None), s.c.last_checked_at < now), s.c.device_id.not_in(excluded))
                .order_by(s.c.next_due_at, s.c.device_id).limit(limit)).mappings().all()
            for row in rows:
                interval = row['snmp_interval_seconds']
                if type(interval) is not int or not 1 <= interval <= 86400 or now > 2**63-1-interval*1_000_000:
                    raise MonitoringError('snmp_configuration_invalid')
                seq = row['issued_seq'] + 1
                conn.execute(update(s).where(s.c.device_id == row['device_id']).values(
                    issued_seq=seq, claim_owner=owner, next_due_at=now+interval*1_000_000))
                tickets.append(SnmpTicket(row['device_id'], row['ipv4_address'], row['generation'], seq,
                    owner, now, row['snmp_community_reference']))
        return tickets

    def abandon(self, ticket):
        with self.transaction() as conn:
            conn.execute(update(s).where(s.c.device_id == ticket.device_id, s.c.claim_owner == ticket.owner,
                s.c.issued_seq == ticket.sequence).values(claim_owner=None))

    def complete(self, ticket, result, clock):
        # Production probe returns only a fully validated, secret-redacted result.
        with self.transaction() as conn:
            if self.vault is not None and not self.vault.unchanged():
                return False
            row = conn.execute(select(s, d.c.ipv4_address, d.c.monitoring_enabled, d.c.deleted_at,
                c.c.snmp_enabled, c.c.snmp_community_reference).select_from(s.join(d).outerjoin(c, c.c.device_id == d.c.id))
                .where(s.c.device_id == ticket.device_id)).mappings().one_or_none()
            if not self._matches(row, ticket):
                return False
            valid = (row['generation'] == ticket.generation and row['ipv4_address'] == ticket.address and
                row['monitoring_enabled'] and row['deleted_at'] is None and row['snmp_enabled'] and
                row['snmp_community_reference'] == ticket.reference and ticket.sequence > row['applied_seq'] and
                (row['last_checked_at'] is None or row['last_checked_at'] < ticket.checked_at))
            if not valid:
                conn.execute(update(s).where(s.c.device_id == ticket.device_id).values(claim_owner=None))
                return False
            now = instant(clock)
            if now < ticket.checked_at or (row['last_applied_at'] is not None and now < row['last_applied_at']):
                raise MonitoringError('monitoring_clock_invalid')
            collection_id = conn.execute(snmp_collections.insert().values(device_id=ticket.device_id,
                collected_at=ticket.checked_at, outcome=result.status.value, uptime_ticks=result.uptime_ticks)).inserted_primary_key[0]
            if result.status == SnmpStatus.SUCCESS:
                self._inventory(conn, ticket, result, row, now, collection_id)
            conn.execute(update(s).where(s.c.device_id == ticket.device_id).values(claim_owner=None,
                applied_seq=ticket.sequence, last_checked_at=ticket.checked_at, last_applied_at=now,
                last_uptime=result.uptime_ticks, inventory_valid=result.status == SnmpStatus.SUCCESS))
        return True

    @staticmethod
    def _inventory(conn, ticket, result, state, now, collection_id):
        current = conn.execute(select(interfaces).where(interfaces.c.device_id == ticket.device_id,
            interfaces.c.retired_at.is_(None))).mappings().all()
        old_counts = Counter(row['description'] for row in current)
        new_counts = Counter(row['ifDescr'] for row in result.interfaces.values())
        # Uptime advances in hundredths. Allow a bounded two-second sampling
        # margin; reboot/wrap/missing uptime and failed discovery break continuity.
        continuity = (state['inventory_valid'] and state['last_uptime'] is not None and
            result.uptime_ticks is not None and state['last_checked_at'] is not None and
            0 <= result.uptime_ticks-state['last_uptime'] <= (ticket.checked_at-state['last_checked_at'])//10_000+200)
        reused = {}
        for old in current:
            item = result.interfaces.get(str(old['if_index']))
            desc = old['description']
            if (continuity and desc and item is not None and item['ifDescr'] == desc and
                    old_counts[desc] == 1 and new_counts[desc] == 1):
                reused[old['if_index']] = old['id']
            else:
                conn.execute(update(interfaces).where(interfaces.c.id == old['id']).values(retired_at=now))
        for index_text, item in result.interfaces.items():
            index = int(index_text)
            interface_id = reused.get(index)
            if interface_id is None:
                interface_id = conn.execute(interfaces.insert().values(device_id=ticket.device_id,
                    if_index=index, description=item['ifDescr'])).inserted_primary_key[0]
            conn.execute(metrics.insert().values(device_id=ticket.device_id, collection_id=collection_id,
                interface_id=interface_id, collected_at=ticket.checked_at, operational_status=item['ifOperStatus'],
                administrative_status=item['ifAdminStatus'],
                in_octets=None if item['ifHCInOctets'] is None else str(item['ifHCInOctets']),
                out_octets=None if item['ifHCOutOctets'] is None else str(item['ifHCOutOctets'])))
