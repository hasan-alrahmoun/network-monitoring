"""PB-12 durable operational pipeline, bounded failure and lifecycle contracts."""
import asyncio
from dataclasses import asdict
from ipaddress import IPv4Address
from pathlib import Path
import socket
import threading
import time

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import select, event

from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
from network_monitoring.infrastructure.icmp_runtime import SchedulerLease
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.syslog import SyslogRepository
from network_monitoring.infrastructure.syslog import parse_datagram
from network_monitoring.infrastructure.syslog_runtime import SyslogRuntime, SyslogSettings, ReceivedEvent

ROOT = Path(__file__).resolve().parents[1]
VALID = b'<13>Oct 25 12:34:56 claimed numbered-'


@pytest.fixture
def db(tmp_path):
    path = tmp_path / 'syslog.sqlite'
    cfg = Config(str(ROOT / 'alembic.ini'))
    cfg.attributes['database_path'] = path
    command.upgrade(cfg, 'head')
    engine = create_sqlite_engine(path)
    try:
        yield engine, cfg
    finally:
        engine.dispose()


def received(payload=VALID+b'1', source='127.0.0.1'):
    return ReceivedEvent(parse_datagram(payload, (source, 1234)), time.time_ns()//1000, time.monotonic())


async def until(predicate, timeout=3):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(.005)


def runtime(engine, executor):
    return SyslogRuntime(SyslogRepository(engine), executor.run, SyslogSettings(True), test_port=0)


@pytest.mark.parametrize('bind', ['0.0.0.0', '224.0.0.1', '255.255.255.255', '::1', 'localhost', 2130706433])
def test_invalid_settings(bind):
    with pytest.raises(ValueError, match='invalid_syslog_configuration'):
        SyslogSettings(True, bind)


@pytest.mark.parametrize('port', [0, -1, 65536, True])
def test_operational_port(port):
    with pytest.raises(ValueError):
        SyslogSettings(True, port=port)


def test_defaults():
    assert SyslogSettings.from_environment({}) == SyslogSettings(False, '127.0.0.1', 5514)
    with pytest.raises(ValueError):
        SyslogSettings.from_environment({'NM_SYSLOG_ENABLED': 'yes'})


def test_legacy_and_constraints(db):
    engine, cfg = db
    command.downgrade(cfg, '0004')
    with engine.begin() as c:
        c.exec_driver_sql("INSERT INTO syslog_messages(received_at,source_address,raw_message) VALUES(1,'1.2.3.4','old')")
    command.upgrade(cfg, 'head')
    with engine.connect() as c:
        row = c.execute(select(m.syslog_messages)).mappings().one()
        assert row['parse_status'] == 'UNKNOWN' and row['raw_bytes'] is None
    for value in (b'', b'x'*2049, 'text'):
        with pytest.raises(Exception):
            with engine.begin() as c:
                c.exec_driver_sql('UPDATE syslog_messages SET raw_bytes=?', (value,))
    with engine.begin() as c:
        with pytest.raises(Exception):
            c.exec_driver_sql("UPDATE syslog_messages SET parse_status='invented'")


def test_association_reassignment_and_raw(db):
    engine, _ = db
    repo = SyslogRepository(engine)
    ip = int(IPv4Address('127.0.0.1'))
    with engine.begin() as c:
        c.execute(m.devices.insert(), [dict(id=1, name='disabled', ipv4_address=ip, monitoring_enabled=False),
                                      dict(id=2, name='claimed', ipv4_address=2, monitoring_enabled=True)])
    queued = received()
    repo.insert_batch([queued, received(b'<13>Oct 25 12:34:56 claimed bad\xff')])
    with engine.begin() as c:
        c.execute(m.devices.update().where(m.devices.c.id == 1).values(ipv4_address=3, deleted_at=42))
        c.execute(m.devices.update().where(m.devices.c.id == 2).values(ipv4_address=ip))
    repo.insert_batch([queued, received(source='127.0.0.2')])
    with engine.connect() as c:
        rows = c.execute(select(m.syslog_messages).order_by(m.syslog_messages.c.id)).mappings().all()
        assert [r['device_id'] for r in rows] == [1, 1, 2, None]
        assert rows[1]['raw_bytes'].endswith(b'\xff')
        assert rows[1]['raw_message'].endswith('\ufffd')
        assert rows[1]['parse_status'] == 'FAILED' and rows[1]['facility'] == 1
        assert rows[0]['received_at'] == queued.received_at


def test_batch_rollback(db):
    engine, _ = db
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TRIGGER fail_second BEFORE INSERT ON syslog_messages WHEN NEW.message LIKE '%2' BEGIN SELECT RAISE(ABORT,'fixture'); END")
    with pytest.raises(Exception):
        SyslogRepository(engine).insert_batch([received(VALID+b'1'), received(VALID+b'2')])
    with engine.connect() as c:
        assert c.execute(select(m.syslog_messages)).all() == []


async def loopback_acceptance(engine):
    executor = DatabaseExecutor()
    rt = runtime(engine, executor)
    try:
        await rt.start()
        before = time.time_ns()//1000
        start = time.monotonic()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for number in range(100):
                sender.sendto(VALID+str(number).encode(), rt.address)
                # Give the real socket receiver turns without a kernel burst assumption.
                await asyncio.sleep(.001)
        await until(lambda: rt.counts.committed == 100, timeout=max(.001, 10-(time.monotonic()-start)))
        elapsed = time.monotonic()-start
        after = time.time_ns()//1000
        await rt.aclose()
        first_counts = asdict(rt.counts)
        assert first_counts == dict(received=100, size_rejected=0, accepted=100, malformed=0,
            queue_dropped=0, persistence_failed=0, shutdown_dropped=0, committed=100)
        engine.dispose()
        # Reopen DB and restart actual receiver/lease, with no schema recreation.
        restarted = create_sqlite_engine(engine.url.database, require_existing=True)
        again = runtime(restarted, executor)
        try:
            await again.start()
            with restarted.connect() as c:
                rows = c.execute(select(m.syslog_messages).order_by(m.syslog_messages.c.id)).mappings().all()
                assert len(rows) == 100
                for i, row in enumerate(rows):
                    assert row['raw_bytes'] == VALID+str(i).encode()
                    assert row['raw_message'] == row['raw_bytes'].decode()
                    assert row['source_address'] == '127.0.0.1'
                    assert before <= row['received_at'] <= after
                    assert row['parse_status'] == 'SUCCESS'
                integrity = c.exec_driver_sql('PRAGMA integrity_check').scalar_one()
                fk = c.exec_driver_sql('PRAGMA foreign_key_check').all()
                assert integrity == 'ok' and fk == []
            return dict(sent=100, **first_counts, elapsed_seconds=elapsed, restart_verified=True,
                        integrity=integrity, foreign_key_violations=len(fk), utc_metadata_verified=True)
        finally:
            await again.aclose()
            restarted.dispose()
    finally:
        await rt.aclose()
        await executor.aclose()


def test_real_udp_100_commit_restart(db):
    asyncio.run(loopback_acceptance(db[0]))


def test_real_boundaries_and_recovery(db):
    async def run():
        executor = DatabaseExecutor()
        rt = runtime(db[0], executor)
        try:
            await rt.start()
            payloads = [b'', b'x', b'x'*2048, b'x'*2049, b'x'*65507, VALID+b'good', b'\xff']
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                for payload in payloads:
                    sender.sendto(payload, rt.address)
                    await asyncio.sleep(.01)
            await until(lambda: rt.counts.received == 7 and rt.counts.committed == 4)
            assert rt.counts.size_rejected == 3 and rt.counts.malformed == 3
            assert not rt.failed and not rt.degraded
            with db[0].connect() as c:
                assert [r[0] for r in c.execute(select(m.syslog_messages.c.raw_bytes))] == [p for p in payloads if 1 <= len(p) <= 2048]
        finally:
            await rt.aclose()
            await executor.aclose()
    asyncio.run(run())


def test_ownership_schema_and_bind_cleanup(db):
    async def run():
        executor = DatabaseExecutor()
        rt, duplicate = runtime(db[0], executor), runtime(db[0], executor)
        icmp = SchedulerLease(db[0].url.database)
        icmp.acquire()
        try:
            assert rt.status['state'] == 'stopped'
            await rt.start()
            with pytest.raises(RuntimeError, match='syslog_startup_failed'):
                await duplicate.start()
            await rt.aclose()
            # A fresh owner works after closure; ownership is database scoped.
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as blocker:
                blocker.bind(('127.0.0.1', 0))
                failed = SyslogRuntime(SyslogRepository(db[0]), executor.run,
                                       SyslogSettings(True, port=blocker.getsockname()[1]))
                with pytest.raises(RuntimeError, match='syslog_startup_failed'):
                    await failed.start()
            fresh = runtime(db[0], executor)
            await fresh.start()
            await fresh.aclose()
            command.downgrade(db[1], '0004')
            old = runtime(db[0], executor)
            with pytest.raises(RuntimeError, match='syslog_startup_failed'):
                await old.start()
        finally:
            icmp.release()
            await rt.aclose()
            await executor.aclose()
    asyncio.run(run())


@pytest.mark.parametrize('cancel_worker', [False, True])
def test_saturation_failure_recovery_and_shutdown(db, cancel_worker):
    async def run():
        executor = DatabaseExecutor()
        rt = runtime(db[0], executor)
        entered, release = threading.Event(), threading.Event()
        original = rt.repository.insert_batch
        def blocked(batch):
            entered.set()
            assert release.wait(5)
            return original(batch)
        rt.repository.insert_batch = blocked
        try:
            await rt.start()
            for _ in range(32):
                rt.queue.put_nowait(received())
            rt.wake.set()
            await until(entered.is_set)
            assert rt.in_flight == 32
            # Real receive producer drops newest while exactly one native job blocks.
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                for _ in range(300):
                    sender.sendto(VALID+b'overflow', rt.address)
                    await asyncio.sleep(.001)
            await until(lambda: rt.counts.received == 300)
            assert rt.queue.qsize() == 256 and rt.counts.queue_dropped == 44
            rt.DRAIN_SECONDS = .02
            if cancel_worker:
                rt.consumer.cancel()
            closer = asyncio.create_task(rt.aclose())
            await asyncio.sleep(.05)
            closer.cancel()
            await asyncio.sleep(.02)
            assert not closer.done() and rt.owned
            assert rt.status['state'] == ('failed' if cancel_worker else 'stopping')
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await closer
            assert rt.counts.committed == 32 and rt.counts.shutdown_dropped == 256
            assert not rt.owned and rt.in_flight == 0
        finally:
            release.set()
            await rt.aclose()
            await executor.aclose()
    asyncio.run(run())


def test_failed_storage_then_commit(db):
    async def run():
        executor = DatabaseExecutor()
        rt = runtime(db[0], executor)
        original = rt.repository.insert_batch
        def fail(batch):
            raise RuntimeError('private payload must never be logged')
        try:
            await rt.start()
            rt.repository.insert_batch = fail
            rt.queue.put_nowait(received())
            rt.wake.set()
            await until(lambda: rt.counts.persistence_failed == 1)
            assert rt.degraded and not rt.failed and not rt.stopping
            rt.repository.insert_batch = original
            rt.queue.put_nowait(received())
            rt.wake.set()
            await until(lambda: rt.counts.committed == 1)
            assert not rt.degraded and rt.failure_reason is None
        finally:
            await rt.aclose()
            await executor.aclose()
    asyncio.run(run())


@pytest.mark.parametrize('mode', ['executor', 'writer', 'locked'])
def test_real_admission_and_locked_storage_recovery(db, mode):
    async def run():
        executor = DatabaseExecutor()
        rt = runtime(db[0], executor)
        gates = []
        release = threading.Event()
        ticket = blocker = None
        try:
            await rt.start()
            if mode == 'executor':
                gates = [asyncio.create_task(executor.run(release.wait, 10)) for _ in range(32)]
                await until(lambda: executor._active == 32)
            elif mode == 'writer':
                admission = db[0]._writer_admission
                admission.CAPACITY = 1
                ticket = admission.acquire()
            else:
                import sqlite3
                blocker = sqlite3.connect(db[0].url.database)
                blocker.execute('BEGIN IMMEDIATE')
            rt.queue.put_nowait(received())
            rt.wake.set()
            await until(lambda: rt.counts.persistence_failed == 1, timeout=8)
            assert rt.counts.committed == 0 and rt.degraded and not rt.failed
            release.set()
            if gates:
                await asyncio.gather(*gates)
            if ticket is not None:
                admission.release(ticket)
                ticket = None
            if blocker is not None:
                blocker.rollback()
                blocker.close()
                blocker = None
            rt.queue.put_nowait(received())
            rt.wake.set()
            await until(lambda: rt.counts.committed == 1)
            assert not rt.degraded
        finally:
            release.set()
            if gates:
                await asyncio.gather(*gates)
            if ticket is not None:
                admission.release(ticket)
            if blocker is not None:
                blocker.close()
            await rt.aclose()
            await executor.aclose()
    asyncio.run(run())


def test_non_sliding_flush_deadline(db):
    async def run():
        executor = DatabaseExecutor()
        rt = runtime(db[0], executor)
        try:
            await rt.start()
            start = time.monotonic()
            rt.queue.put_nowait(received())
            rt.wake.set()
            for _ in range(6):
                await asyncio.sleep(.025)
                rt.queue.put_nowait(received())
                rt.wake.set()
            assert rt.counts.committed > 0
            assert time.monotonic()-start < 1
        finally:
            await rt.aclose()
            await executor.aclose()
    asyncio.run(run())


@pytest.mark.parametrize('revision', ['0002', '0003', '0004', '0005', '0006', '0007'])
def test_explicit_revision_modes(db, revision):
    from network_monitoring.infrastructure.auth.runtime import open_engine, build_runtime
    from network_monitoring.infrastructure.security.config import SecuritySettings
    from network_monitoring.application.monitoring import MonitoringSettings
    from network_monitoring.application.snmp_monitoring import SnmpSettings
    from types import SimpleNamespace
    command.downgrade(db[1], revision)
    async def run():
        settings = SecuritySettings('local-development', 'http://127.0.0.1:8000',
                                    '127.0.0.1', (), False, bytes(range(32)))
        engine = open_engine(db[0].url.database)
        rt = await build_runtime(settings, engine)
        assert rt.syslog is None
        await rt.aclose()
        for icmp, snmp in [(True, False), (False, True), (True, True)]:
            engine = open_engine(db[0].url.database)
            kwargs = dict(monitoring_settings=MonitoringSettings(icmp), snmp_settings=SnmpSettings(snmp),
                          snmp_vault=SimpleNamespace(close=lambda: None))
            if revision == '0002' or (snmp and revision not in {'0006','0007'}):
                with pytest.raises(Exception, match='storage_unavailable'):
                    await build_runtime(settings, engine, **kwargs)
            else:
                rt = await build_runtime(settings, engine, **kwargs)
                await rt.aclose()
    asyncio.run(run())


def test_cross_process_syslog_owner(db, tmp_path):
    import subprocess
    from concurrent.futures import ThreadPoolExecutor
    from network_monitoring.infrastructure.icmp_runtime import worker_python, worker_environment
    script = tmp_path / 'syslog_owner.py'
    script.write_text("import sys\nfrom network_monitoring.infrastructure.icmp_runtime import SchedulerLease\n"
                      "lease=SchedulerLease(sys.argv[1],namespace='syslog');lease.acquire()\n"
                      "print('READY',flush=True)\ninput()\nlease.release()\n")
    process = subprocess.Popen([worker_python(), str(script), db[0].url.database],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, env=worker_environment())
    try:
        with ThreadPoolExecutor(1) as pool:
            assert pool.submit(process.stdout.readline).result(5).strip() == 'READY'
        other = SchedulerLease(db[0].url.database, namespace='syslog')
        with pytest.raises(RuntimeError):
            other.acquire()
        process.kill()
        process.wait(5)
        other.acquire()
        other.release()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(5)
        process.stdin.close()
        process.stdout.close()


@pytest.mark.parametrize('worker', ['receiver', 'consumer'])
def test_terminal_worker_failure_stops_only_syslog(db, worker):
    async def run():
        executor = DatabaseExecutor()
        rt = runtime(db[0], executor)
        try:
            await rt.start()
            await asyncio.sleep(.01)
            getattr(rt, worker).cancel()
            await until(lambda: rt.failed)
            assert rt.stopping and rt.status['state'] == 'failed'
            assert await executor.run(lambda: 42) == 42
        finally:
            await rt.aclose()
            await executor.aclose()
    asyncio.run(run())


def test_app_startup_cleanup_and_public_health(db):
    from fastapi.testclient import TestClient
    from network_monitoring.main import create_app, RAW_PEER_CONTRACT
    from network_monitoring.infrastructure.security.config import SecuritySettings
    from network_monitoring.application.monitoring import MonitoringSettings
    settings = SecuritySettings('local-development', 'http://127.0.0.1:8000',
                                '127.0.0.1', (), False, bytes(range(32)))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as blocker:
        blocker.bind(('127.0.0.1', 0))
        port = blocker.getsockname()[1]
        app = create_app(settings=settings, database_path=db[0].url.database,
            transport_contract=RAW_PEER_CONTRACT, monitoring_settings=MonitoringSettings(True),
            syslog_settings=SyslogSettings(True, port=port))
        with pytest.raises(RuntimeError, match='syslog_startup_failed'):
            with TestClient(app):
                pass
    # Failed Syslog startup releases even an already-started monitoring owner.
    lease = SchedulerLease(db[0].url.database)
    lease.acquire()
    lease.release()
    app = create_app(settings=settings, database_path=db[0].url.database,
        transport_contract=RAW_PEER_CONTRACT, monitoring_settings=MonitoringSettings(True),
        syslog_settings=SyslogSettings(True, port=port))
    with TestClient(app, client=('127.0.0.1', 12345)) as client:
        rt = app.state.auth_runtime
        assert rt.syslog.owned and rt.monitoring is not None
        rt.syslog.failed = True
        assert client.get('/health').status_code == 200
    assert not rt.syslog.owned


def test_local_interface_validation():
    from network_monitoring.infrastructure.syslog_interfaces import local_unicast
    assert local_unicast('127.0.0.1')
    assert not local_unicast('255.255.255.255')
    assert not local_unicast('192.0.2.233')
