"""Private real UDP/commit/restart acceptance. No HTTP surface or live database."""
import asyncio
from dataclasses import asdict
import json
from pathlib import Path
import platform
import socket
import sqlite3
import sys
import tempfile
import time

from alembic import command
from alembic.config import Config
from sqlalchemy import select

from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.models import syslog_messages
from network_monitoring.infrastructure.persistence.syslog import SyslogRepository
from network_monitoring.infrastructure.syslog_runtime import SyslogRuntime, SyslogSettings


async def check(directory):
    path = Path(directory) / 'acceptance.sqlite'
    root = Path(__file__).resolve().parents[1]
    cfg = Config(str(root / 'alembic.ini'))
    cfg.attributes['database_path'] = path
    command.upgrade(cfg, 'head')
    executor = DatabaseExecutor()
    engine = create_sqlite_engine(path)
    rt = SyslogRuntime(SyslogRepository(engine), executor.run, SyslogSettings(True), test_port=0)
    expected = [f'<13>Oct 25 12:34:56 untrusted-host PB12-{n:03d}'.encode() for n in range(100)]
    try:
        await rt.start()
        before = time.time_ns()//1000
        start = time.monotonic()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for payload in expected:
                sender.sendto(payload, rt.address)
                await asyncio.sleep(.001)
        async with asyncio.timeout(max(.001, 10-(time.monotonic()-start))):
            while rt.counts.committed < 100:
                await asyncio.sleep(.005)
        elapsed = time.monotonic()-start
        after = time.time_ns()//1000
        await rt.aclose()
        counts = asdict(rt.counts)
        assert counts == dict(received=100, accepted=100, size_rejected=0, malformed=0,
                             queue_dropped=0, persistence_failed=0, shutdown_dropped=0, committed=100)
        engine.dispose()
        engine = create_sqlite_engine(path, require_existing=True)
        rt = SyslogRuntime(SyslogRepository(engine), executor.run, SyslogSettings(True), test_port=0)
        await rt.start()
        with engine.connect() as c:
            rows = c.execute(select(syslog_messages).order_by(syslog_messages.c.id)).mappings().all()
            assert len(rows) == 100
            for row, payload in zip(rows, expected, strict=True):
                assert row['raw_bytes'] == payload and row['raw_message'] == payload.decode()
                assert row['message'] == payload.decode().split(' ', 4)[-1]
                assert row['source_address'] == '127.0.0.1' and row['device_id'] is None
                assert row['parse_status'] == 'SUCCESS' and row['facility'] == 1 and row['severity'] == 5
                assert before <= row['received_at'] <= after
            integrity = c.exec_driver_sql('PRAGMA integrity_check').scalar_one()
            fk_count = len(c.exec_driver_sql('PRAGMA foreign_key_check').all())
            assert integrity == 'ok' and fk_count == 0
        return dict(platform=platform.platform(), python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                    sent=100, **counts, elapsed_seconds=elapsed, restart_verified=True,
                    exact_content_source_utc_verified=True, integrity=integrity, foreign_key_violations=fk_count)
    finally:
        await rt.aclose()
        await executor.aclose()
        engine.dispose()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='nm-pb12-') as directory:
        result = asyncio.run(check(directory))
    output = json.dumps(result, indent=2)+'\n'
    if len(sys.argv) == 2:
        Path(sys.argv[1]).write_text(output, encoding='utf-8')
    print(output, end='')
