"""Stored SNMP observations; stable epochs, no protocol or vault access."""
from sqlalchemy import and_, select, tuple_

from network_monitoring.application.auth_ports import AuthFailure
from .models import configurations, devices, interfaces, metrics, snmp_collections, snmp_monitoring_state
from .telemetry_reads import ReadRepository, clipped, text_value, page_rows, timestamp_value


COLLECTION = ('id', 'device_id', 'collected_at', 'outcome', 'uptime_ticks')
SAMPLE = ('id', 'device_id', 'interface_id', 'collection_id', 'collected_at',
          'administrative_status', 'operational_status', 'in_octets', 'out_octets')


def collection_statement(device_id):
    return select(*(snmp_collections.c[k] for k in COLLECTION)).where(snmp_collections.c.device_id == device_id)


def sample_statement(): return select(*(metrics.c[k] for k in SAMPLE))


def record_values(values):
    result = dict(values)
    result['collected_at'] = timestamp_value(result['collected_at'])
    return result


def record(row): return None if row is None else record_values(row._mapping)


def interface_columns():
    return [interfaces.c.id, interfaces.c.device_id, interfaces.c.if_index,
            clipped(interfaces.c.description, 1024).label('description'), interfaces.c.retired_at]


def public_interface(row):
    description, truncated = text_value(row.description, 1024)
    return dict(id=row.id, device_id=row.device_id, if_index=row.if_index,
                description=description, description_truncated=truncated,
                retired_at=timestamp_value(row.retired_at, nullable=True))


class SnmpReadRepository(ReadRepository):
    def summary(self, c, now, device_id):
        latest = c.execute(collection_statement(device_id).order_by(
            snmp_collections.c.collected_at.desc(), snmp_collections.c.id.desc()).limit(1)).one_or_none()
        success = c.execute(collection_statement(device_id).where(snmp_collections.c.outcome == 'SUCCESS')
            .order_by(snmp_collections.c.collected_at.desc(), snmp_collections.c.id.desc()).limit(1)).one_or_none()
        config = c.execute(select(devices.c.monitoring_enabled, configurations.c.snmp_enabled,
            configurations.c.snmp_interval_seconds).select_from(devices.outerjoin(configurations))
            .where(devices.c.id == device_id)).one()
        state = c.execute(select(snmp_monitoring_state.c.last_applied_at,
            snmp_monitoring_state.c.inventory_valid).where(snmp_monitoring_state.c.device_id == device_id)).one_or_none()
        attempt_time = timestamp_value(latest.collected_at) if latest else None
        success_time = timestamp_value(success.collected_at) if success else None
        applied = timestamp_value(state.last_applied_at, nullable=True) if state else None
        def age(value): return None if value is None or value > now else now-value
        return dict(monitoring=dict(device_enabled=config.monitoring_enabled, snmp_enabled=config.snmp_enabled,
                snmp_interval_seconds=config.snmp_interval_seconds), latest_collection=record(latest),
            last_successful_collection=record(success), latest_applied_at_us=applied,
            inventory_continuity_valid=state.inventory_valid if state else None,
            last_attempt_age_us=age(attempt_time), last_success_age_us=age(success_time),
            clock_skew=any(t is not None and t > now for t in (attempt_time, success_time, applied)))

    def retrieve(self, actor, clock, kind, device_id, interface_id, event_id, query):
        with self.snapshot(actor, clock, {'0006', '0007'}) as (c, now):
            device = self.device(c, device_id)
            result = dict(device=device, read_at_us=now)
            if kind == 'summary': result.update(self.summary(c, now, device_id))
            elif kind == 'interfaces':
                summary = self.summary(c, now, device_id)
                last = summary['last_successful_collection']
                # One bounded outer join for the page, never per-interface reads.
                join = interfaces.outerjoin(metrics, and_(metrics.c.interface_id == interfaces.c.id,
                    metrics.c.device_id == device_id, metrics.c.collection_id == (last['id'] if last else -1)))
                statement = select(*interface_columns(), *(metrics.c[k].label('sample_'+k) for k in SAMPLE))
                rows = c.execute(statement.select_from(join).where(interfaces.c.device_id == device_id,
                    interfaces.c.retired_at.is_(None), interfaces.c.if_index > query.after_if_index)
                    .order_by(interfaces.c.if_index).limit(query.limit+1)).all()
                items = []
                for row in rows[:query.limit]:
                    item = public_interface(row)
                    item['latest_sample'] = (record_values({k: row._mapping['sample_'+k] for k in SAMPLE})
                                             if row.sample_id is not None else None)
                    items.append(item)
                result.update(snmp=summary, interfaces=items,
                    next_cursor=dict(after_if_index=items[-1]['if_index']) if len(rows) > query.limit else None)
            elif kind in {'interface', 'history'}:
                row = c.execute(select(*interface_columns()).where(interfaces.c.id == interface_id,
                    interfaces.c.device_id == device_id)).one_or_none()
                if row is None: raise AuthFailure('interface_not_found')
                item = public_interface(row)
                statement = sample_statement().where(metrics.c.interface_id == interface_id,
                    metrics.c.device_id == device_id)
                if kind == 'interface':
                    item['latest_sample'] = record(c.execute(statement.order_by(metrics.c.collected_at.desc(),
                        metrics.c.id.desc()).limit(1)).one_or_none())
                    result['interface'] = item
                else:
                    result['interface'] = item
                    result.update(self.history(c, query, statement, metrics, 'samples'))
            elif kind == 'collections':
                result.update(self.history(c, query, collection_statement(device_id), snmp_collections, 'collections'))
            else: raise AuthFailure('invalid_read_input')
        return result

    @staticmethod
    def history(c, query, statement, table, key):
        statement = statement.where(table.c.collected_at >= query.from_us, table.c.collected_at <= query.to_us)
        if query.cursor_time is not None:
            statement = statement.where(tuple_(table.c.collected_at, table.c.id) >
                                        tuple_(query.cursor_time, query.cursor_id))
        rows, more = page_rows(c, statement, query.limit, table.c.collected_at, table.c.id)
        return dict(from_us=query.from_us, to_us=query.to_us, **{key: [record(row) for row in rows]},
            next_cursor=dict(after_collected_at=rows[-1].collected_at, after_id=rows[-1].id) if more else None)
