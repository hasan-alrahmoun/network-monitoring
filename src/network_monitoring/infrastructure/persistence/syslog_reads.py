"""Bounded original-association Syslog projections, never reparsed."""
import base64

from sqlalchemy import select, func, tuple_

from network_monitoring.application.auth_ports import AuthFailure
from .models import devices, syslog_messages as events
from .telemetry_reads import ReadRepository, clipped, text_value, page_rows, timestamp_value


class SyslogReadRepository(ReadRepository):
    def statement(self, detail=False):
        text_cap, host_cap = (8192, 512) if detail else (256, 128)
        columns = [events.c[k] for k in ('id', 'received_at', 'device_id', 'parse_status', 'severity', 'facility')]
        for key, cap in (('source_address', 64), ('hostname', host_cap),
                         ('raw_message', text_cap), ('message', text_cap)):
            columns.append(clipped(events.c[key], cap).label(key))
        columns += [devices.c.id.label('linked_id'), clipped(devices.c.name, 512).label('device_name'),
                    devices.c.ipv4_address, devices.c.deleted_at,
                    events.c.raw_bytes.is_not(None).label('raw_bytes_available')]
        if detail:
            # Check length without materializing a possibly corrupt huge blob.
            columns += [func.length(events.c.raw_bytes).label('raw_length'),
                        func.substr(events.c.raw_bytes, 1, 2049).label('raw_bytes')]
        return select(*columns).select_from(events.outerjoin(devices, events.c.device_id == devices.c.id))

    @staticmethod
    def public(row, detail=False):
        from ipaddress import IPv4Address
        item = {k: row._mapping[k] for k in ('id', 'received_at', 'device_id', 'parse_status',
                                            'severity', 'facility', 'raw_bytes_available')}
        item['received_at'] = timestamp_value(row.received_at)
        item['device'] = None
        if row.linked_id is not None:
            name, truncated = text_value(row.device_name, 512)
            item['device'] = dict(id=row.linked_id, name=name, name_truncated=truncated,
                ipv4_address=str(IPv4Address(row.ipv4_address)),
                deleted_at=timestamp_value(row.deleted_at, nullable=True))
        for key, cap in (('source_address', 64), ('hostname', 512 if detail else 128),
                         ('raw_message', 8192 if detail else 256), ('message', 8192 if detail else 256)):
            value, truncated = text_value(row._mapping[key], cap)
            target = key+'_preview' if not detail and key in {'raw_message', 'message'} else key
            item[target], item[key+'_truncated'] = value, truncated
        item['pri'] = row.facility*8+row.severity if row.facility is not None and row.severity is not None else None
        if detail:
            raw = row.raw_bytes
            if raw is not None and (not isinstance(raw, bytes) or not 1 <= row.raw_length <= 2048 or len(raw) != row.raw_length):
                raise AuthFailure('storage_unavailable')
            item['raw_bytes_base64'] = None if raw is None else base64.b64encode(raw).decode('ascii')
        return item

    def retrieve(self, actor, clock, kind, device_id, interface_id, event_id, query):
        with self.snapshot(actor, clock, {'0005', '0006', '0007'}) as (c, now):
            if kind == 'event':
                row = c.execute(self.statement(True).where(events.c.id == event_id)).one_or_none()
                if row is None: raise AuthFailure('event_not_found')
                result = dict(read_at_us=now, **self.public(row, True))
            else:
                statement = self.statement().where(events.c.received_at >= query.from_us,
                                                    events.c.received_at <= query.to_us)
                for key in ('device_id', 'source_address', 'parse_status'):
                    value = getattr(query, key)
                    if value is not None: statement = statement.where(events.c[key] == value)
                if query.association == 'linked': statement = statement.where(events.c.device_id.is_not(None))
                if query.association == 'unlinked': statement = statement.where(events.c.device_id.is_(None))
                if query.severity == 'unknown': statement = statement.where(events.c.severity.is_(None))
                elif query.severity is not None: statement = statement.where(events.c.severity == query.severity)
                if query.cursor_time is not None:
                    statement = statement.where(tuple_(events.c.received_at, events.c.id) <
                                                tuple_(query.cursor_time, query.cursor_id))
                rows, more = page_rows(c, statement, query.limit, events.c.received_at, events.c.id, True)
                result = dict(read_at_us=now, from_us=query.from_us, to_us=query.to_us,
                    events=[self.public(row) for row in rows], next_cursor=(dict(
                        before_received_at=rows[-1].received_at, before_id=rows[-1].id) if more else None))
        return result
