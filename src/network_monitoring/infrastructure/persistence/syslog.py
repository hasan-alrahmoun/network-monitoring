"""Short atomic writes; identity is resolved under the same writer turn."""
from ipaddress import IPv4Address

from sqlalchemy import select

from .models import devices, syslog_messages


class SyslogRepository:
    def __init__(self, engine):
        self.engine = engine

    def require_schema(self):
        with self.engine.connect() as c:
            if c.exec_driver_sql('SELECT version_num FROM alembic_version').scalar_one() not in {'0005','0006','0007'}:
                raise RuntimeError('syslog_schema_required')
            c.execute(select(syslog_messages).limit(0))

    def insert_batch(self, batch):
        if not 1 <= len(batch) <= 32:
            raise ValueError('invalid_syslog_batch')
        with self.engine.connect().execution_options(sqlite_begin_immediate=True) as c:
            with c.begin():
                rows = []
                for event in batch:
                    msg = event.message
                    device_id = c.scalar(select(devices.c.id).where(
                        devices.c.ipv4_address == int(IPv4Address(msg.sender_ip)),
                        devices.c.deleted_at.is_(None)))
                    rows.append(dict(device_id=device_id, received_at=event.received_at,
                        source_address=msg.sender_ip, raw_message=msg.raw_text,
                        raw_bytes=msg.raw_bytes, parse_status='SUCCESS' if msg.parsed else 'FAILED',
                        severity=msg.severity, facility=msg.facility, hostname=msg.hostname,
                        message=msg.content))
                c.execute(syslog_messages.insert(), rows)
        return len(rows)
