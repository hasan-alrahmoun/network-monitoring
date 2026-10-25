"""Syslog failures preserve meaningful state and independent active schedulers."""
import asyncio

from sqlalchemy import select

from network_monitoring.application.icmp import ProbeResult, ProbeStatus
from network_monitoring.application.icmp_scheduler import IcmpScheduler
from network_monitoring.application.monitoring import MonitoringSettings
from network_monitoring.application.snmp_monitoring import SnmpSettings, SnmpScheduler
from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
from network_monitoring.infrastructure.icmp_runtime import SchedulerLease
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.syslog import SyslogRepository
from network_monitoring.infrastructure.snmp_runtime import SharedLeaseMember, MonitoringGroup
from network_monitoring.infrastructure.syslog_runtime import SyslogRuntime, SyslogSettings
from test_icmp_monitoring import db, apply as icmp_apply
from test_snmp_monitoring import enable, apply as snmp_apply, success
from test_operational_syslog import received, until


def test_failures_preserve_outage_alert_inventory_and_healthy_scheduling(db):
    icmp_repo = db.repo
    icmp_apply(db, 'NO_RESPONSE')
    icmp_apply(db, 'NO_RESPONSE')  # meaningful DOWN state and an open outage alert
    enable(db)
    snmp_apply(db, success())
    snmp_repo = db.repo
    with db.engine.begin() as c:
        c.execute(m.configurations.update().values(icmp_enabled=True))
    tables = (m.devices, m.icmp_monitoring_state, m.icmp_checks, m.transitions, m.alerts,
              m.snmp_monitoring_state, m.snmp_collections, m.interfaces, m.metrics)
    def snapshot():
        with db.engine.connect() as c:
            return [c.execute(select(table).order_by(*table.primary_key.columns)).all() for table in tables]
    baseline = snapshot()

    async def run():
        executor = DatabaseExecutor()
        rt = SyslogRuntime(SyslogRepository(db.engine), executor.run, SyslogSettings(True), test_port=0)
        def fail(batch):
            raise RuntimeError('private fixture')
        rt.repository.insert_batch = fail
        class Probe:
            def __init__(self, value):
                self.value, self.calls = value, 0
            async def probe(self, ticket):
                self.calls += 1
                return self.value
            async def aclose(self):
                pass
        icmp_probe = Probe(ProbeResult(ProbeStatus.NO_RESPONSE))
        snmp_probe = Probe(success(uptime=200))
        icmp = IcmpScheduler(icmp_repo, executor.run, icmp_probe, SharedLeaseMember(),
                             MonitoringSettings(True, tick_s=.05), db.clock)
        snmp = SnmpScheduler(snmp_repo, executor.run, snmp_probe, SharedLeaseMember(),
                             SnmpSettings(True, tick_s=.05), db.clock)
        group = MonitoringGroup(SchedulerLease(db.path), [icmp, snmp])
        try:
            await rt.start()
            rt.queue.put_nowait(received(b'\xff'))
            rt.wake.set()
            await until(lambda: rt.counts.persistence_failed == 1)
            assert snapshot() == baseline
            # Healthy protocol schedulers keep executing despite Syslog degraded state.
            await group.start()
            db.clock.now += 100_000_000
            icmp.wake.set()
            snmp.wake.set()
            await until(lambda: icmp_probe.calls > 0 and snmp_probe.calls > 0)
            await until(lambda: not icmp.tasks and not snmp.tasks)
            rt.consumer.cancel()  # terminal Syslog failure must leave group running
            await until(lambda: rt.failed)
            first = icmp_probe.calls, snmp_probe.calls
            db.clock.now += 100_000_000
            icmp.wake.set()
            snmp.wake.set()
            await until(lambda: icmp_probe.calls > first[0] and snmp_probe.calls > first[1])
            await until(lambda: not icmp.tasks and not snmp.tasks)
            assert not group.failed and not icmp.stopping and not snmp.stopping
            with db.engine.connect() as c:
                assert c.scalar(select(m.devices.c.availability_status)) == 'DOWN'
                assert c.scalar(select(m.alerts.c.status)) == 'OPEN'
                assert c.execute(select(m.interfaces).where(m.interfaces.c.retired_at.is_(None))).one()
        finally:
            rt.stop_admission()
            for scheduler in group.schedulers:
                scheduler.stopping = True
                scheduler.wake.set()
            await rt.aclose()
            await group.aclose()
            await executor.aclose()
    asyncio.run(run())
