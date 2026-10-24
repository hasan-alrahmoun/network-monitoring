"""UC-06 on real migrated DELETE databases: fencing, atomicity and outage episodes."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Barrier
from types import SimpleNamespace

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import select,func

from network_monitoring.application.icmp import ProbeResult,ProbeStatus
from network_monitoring.application.monitoring import MonitoringError
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.monitoring import MonitoringRepository
from network_monitoring.infrastructure.persistence import models as m

OWNER='a'*32
TABLES=(m.devices,m.icmp_monitoring_state,m.icmp_checks,m.transitions,m.alerts)


class Clock:
    now=1_000_000
    def __call__(self):return self.now


@pytest.fixture
def db(tmp_path):
    path=tmp_path/'monitor.sqlite'
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'));cfg.attributes['database_path']=path
    command.upgrade(cfg,'head')
    engine=create_sqlite_engine(path)
    with engine.begin() as c:
        c.execute(m.devices.insert().values(name='lab',ipv4_address=2130706433))
        c.execute(m.configurations.insert().values(device_id=1,icmp_interval_seconds=1,snmp_interval_seconds=60))
    env=SimpleNamespace(path=path,engine=engine,repo=MonitoringRepository(engine),clock=Clock(),cfg=cfg)
    try:yield env
    finally:
        with engine.connect() as c:
            assert c.exec_driver_sql('PRAGMA integrity_check').scalar_one()=='ok'
            assert c.exec_driver_sql('PRAGMA foreign_key_check').all()==[]
            assert [c.exec_driver_sql('PRAGMA '+p).scalar_one() for p in ('journal_mode','synchronous','foreign_keys','busy_timeout')]==['delete',2,1,5000]
        engine.dispose()


def snapshot(db):
    with db.engine.connect() as c:
        return [list(map(tuple,c.execute(select(t).order_by(*t.primary_key.columns)).all())) for t in TABLES]


def state(db):
    with db.engine.connect() as c:
        return c.execute(select(m.devices.c.availability_status,m.icmp_monitoring_state.c.consecutive_failures)
            .join(m.icmp_monitoring_state)).one()


def ticket(db):
    tickets=db.repo.claim(OWNER,1,db.clock)
    assert len(tickets)==1
    return tickets[0]


def result(outcome):
    return ProbeResult(ProbeStatus(outcome),0.5 if outcome=='SUCCESS' else None)


def apply(db,outcome):
    job=ticket(db)
    assert db.repo.complete(job,result(outcome),db.clock)
    db.clock.now+=1_000_001
    return job


def test_full_outage_execution_error_and_recovery_sequence(db):
    apply(db,'NO_RESPONSE');assert state(db)==('UNKNOWN',1)
    apply(db,'EXECUTION_ERROR');assert state(db)==('UNKNOWN',1)
    apply(db,'NO_RESPONSE');assert state(db)==('DOWN',2)
    for _ in range(3):apply(db,'NO_RESPONSE')
    apply(db,'EXECUTION_ERROR');assert state(db)==('DOWN',2)
    with db.engine.connect() as c:
        assert c.scalar(select(func.count()).select_from(m.alerts))==1
        assert c.scalar(select(m.alerts.c.status))=='OPEN'
    apply(db,'SUCCESS');assert state(db)==('UP',0)
    with db.engine.connect() as c:
        assert c.scalar(select(m.alerts.c.status))=='RESOLVED'
        assert c.scalar(select(m.alerts.c.resolved_at)) is not None
    apply(db,'NO_RESPONSE');assert state(db)==('UP',1)
    apply(db,'NO_RESPONSE');assert state(db)==('DOWN',2)
    apply(db,'SUCCESS')
    with db.engine.connect() as c:
        assert c.execute(select(m.alerts.c.status).order_by(m.alerts.c.id)).scalars().all()==['RESOLVED','RESOLVED']
        assert c.execute(select(m.transitions.c.previous_status,m.transitions.c.new_status)).all()==[
            ('UNKNOWN','DOWN'),('DOWN','UP'),('UP','DOWN'),('DOWN','UP')]
        assert c.scalar(select(func.count()).select_from(m.icmp_checks).where(m.icmp_checks.c.outcome=='EXECUTION_ERROR',m.icmp_checks.c.rtt_ms.is_(None)))==2


def test_initial_success_has_no_outage_or_recovery_alert(db):
    apply(db,'SUCCESS')
    assert state(db)==('UP',0)
    with db.engine.connect() as c:assert c.scalar(select(func.count()).select_from(m.alerts))==0


def test_acknowledged_outage_resolves_without_changing_ack_metadata(db):
    apply(db,'NO_RESPONSE');apply(db,'NO_RESPONSE')
    with db.engine.begin() as c:
        c.execute(m.roles.insert().values(id=1,name='Administrator'))
        c.execute(m.users.insert().values(id=1,username='test-only',password_hash='test-only',role_id=1))
        c.execute(m.alerts.update().values(status='ACKNOWLEDGED',acknowledged_at=db.clock.now,acknowledged_by_id=1))
    ack=db.clock.now
    apply(db,'SUCCESS')
    with db.engine.connect() as c:
        assert c.execute(select(m.alerts.c.status,m.alerts.c.acknowledged_at,m.alerts.c.acknowledged_by_id)).one()==('RESOLVED',ack,1)


@pytest.mark.parametrize('switch',['device','icmp'])
def test_disable_preserves_state_reenable_resets_counter(db,switch):
    apply(db,'SUCCESS');apply(db,'NO_RESPONSE')
    table,column=(m.devices,m.devices.c.monitoring_enabled) if switch=='device' else (m.configurations,m.configurations.c.icmp_enabled)
    with db.engine.begin() as c:c.execute(table.update().values({column:False}))
    assert state(db)==('UP',1)
    assert db.repo.claim(OWNER,1,db.clock)==[]
    with db.engine.begin() as c:c.execute(table.update().values({column:True}))
    assert state(db)==('UP',0)
    apply(db,'NO_RESPONSE');assert state(db)==('UP',1)


@pytest.mark.parametrize('change',['address','interval','disable-enable','icmp-toggle','delete','config-replace','reference'])
def test_configuration_generations_reject_stale_and_aba_results(db,change):
    job=ticket(db)
    with db.engine.begin() as c:
        if change=='address':
            c.execute(m.devices.update().values(ipv4_address=2130706434));c.execute(m.devices.update().values(ipv4_address=job.address))
        elif change=='interval':
            c.execute(m.configurations.update().values(icmp_interval_seconds=2));c.execute(m.configurations.update().values(icmp_interval_seconds=1))
        elif change=='disable-enable':
            c.execute(m.devices.update().values(monitoring_enabled=False));c.execute(m.devices.update().values(monitoring_enabled=True))
        elif change=='icmp-toggle':
            c.execute(m.configurations.update().values(icmp_enabled=False));c.execute(m.configurations.update().values(icmp_enabled=True))
        elif change=='delete':c.execute(m.devices.update().values(deleted_at=db.clock.now,monitoring_enabled=False))
        elif change=='config-replace':
            c.execute(m.configurations.delete());c.execute(m.configurations.insert().values(device_id=1,icmp_interval_seconds=1,snmp_interval_seconds=60))
        else:c.execute(m.configurations.update().values(snmp_community_reference='snmp-ref:00000000-0000-0000-0000-000000000001'))
    assert not db.repo.complete(job,result('NO_RESPONSE'),db.clock)
    assert state(db)==('UNKNOWN',0)
    with db.engine.connect() as c:
        assert c.scalar(select(func.count()).select_from(m.icmp_checks))==0
        assert c.scalar(select(m.icmp_monitoring_state.c.claim_owner)) is None


def test_claims_bound_overlap_replays_ordering_and_recovery(db):
    first=ticket(db)
    assert db.repo.claim(OWNER,1,db.clock)==[]
    db.repo.abandon(first)
    db.clock.now+=1_000_001
    newer=ticket(db)
    before=snapshot(db)
    assert not db.repo.complete(first,result('NO_RESPONSE'),db.clock)
    db.repo.abandon(first)
    assert snapshot(db)==before
    assert db.repo.complete(newer,result('SUCCESS'),db.clock)
    before=snapshot(db)
    assert not db.repo.complete(newer,result('NO_RESPONSE'),db.clock)
    assert snapshot(db)==before
    db.clock.now+=1_000_001
    abandoned=ticket(db)
    db.repo.recover()
    before=snapshot(db)
    assert not db.repo.complete(abandoned,result('NO_RESPONSE'),db.clock)
    assert snapshot(db)==before
    assert state(db)==('UP',0)


def test_noop_config_does_not_invalidate_and_clock_rollback_fails_closed(db):
    job=ticket(db)
    with db.engine.begin() as c:
        c.execute(m.configurations.update().values(icmp_interval_seconds=1))
        c.execute(m.devices.update().values(monitoring_enabled=True))
    before=snapshot(db)
    with pytest.raises(MonitoringError,match='monitoring_clock_invalid'):
        db.repo.complete(job,result('SUCCESS'),lambda:job.checked_at-1)
    assert snapshot(db)==before
    assert db.repo.complete(job,result('SUCCESS'),db.clock)


@pytest.mark.parametrize('stage',['check','transition','device','counter','alert-create','alert-resolve','commit'])
def test_atomic_rollback_and_explicit_replay_after_failure(db,monkeypatch,stage):
    apply(db,'NO_RESPONSE')
    if stage=='alert-resolve':apply(db,'NO_RESPONSE')
    job=ticket(db);before=snapshot(db)
    outcome='SUCCESS' if stage=='alert-resolve' else 'NO_RESPONSE'
    prefixes={'check':'INSERT INTO icmp_checks ','transition':'INSERT INTO status_transitions ',
        'device':'UPDATE devices ','counter':'UPDATE icmp_monitoring_state ',
        'alert-create':'INSERT INTO alerts ','alert-resolve':'UPDATE alerts '}
    execute,commit=db.engine.dialect.do_execute,db.engine.dialect.do_commit
    def fault(cursor,statement,parameters,context=None):
        if stage in prefixes and statement.startswith(prefixes[stage]):
            raise sqlite3.OperationalError('test-only rollback failure')
        return execute(cursor,statement,parameters,context)
    def failed_commit(connection):raise sqlite3.OperationalError('test-only commit failure')
    with monkeypatch.context() as patch:
        patch.setattr(db.engine.dialect,'do_execute',fault)
        if stage=='commit':patch.setattr(db.engine.dialect,'do_commit',failed_commit)
        with pytest.raises(MonitoringError,match='monitoring_storage_unavailable'):db.repo.complete(job,result(outcome),db.clock)
    assert snapshot(db)==before
    assert db.repo.complete(job,result(outcome),db.clock)
    assert not db.repo.complete(job,result(outcome),db.clock)
    with db.engine.connect() as c:assert c.scalar(select(func.count()).select_from(m.alerts))==1


def test_independent_concurrent_completions_accept_only_one(db):
    apply(db,'NO_RESPONSE');job=ticket(db)
    engines=[create_sqlite_engine(db.path) for _ in range(2)];barrier=Barrier(2)
    def finish(index):
        barrier.wait(timeout=3)
        return MonitoringRepository(engines[index]).complete(job,result('NO_RESPONSE'),db.clock)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs=[pool.submit(finish,i) for i in range(2)]
            assert sorted(j.result(timeout=6) for j in jobs)==[False,True]
        with db.engine.connect() as c:assert c.scalar(select(func.count()).select_from(m.alerts))==1
    finally:
        for engine in engines:engine.dispose()


@pytest.mark.parametrize('after_commit',[False,True])
def test_process_crash_cannot_split_state_and_alert(db,tmp_path,after_commit):
    apply(db,'NO_RESPONSE');job=ticket(db);before=snapshot(db)
    script=tmp_path/'crash.py'
    script.write_text('''import json,os,sys
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.monitoring import MonitoringRepository
from network_monitoring.application.monitoring import ProbeTicket
from network_monitoring.application.icmp import ProbeResult,ProbeStatus
engine=create_sqlite_engine(sys.argv[1]);original=engine.dialect.do_commit
def crash(connection):
    if sys.argv[2]=='True':original(connection)
    os._exit(17)
engine.dialect.do_commit=crash
MonitoringRepository(engine).complete(ProbeTicket(**json.load(sys.stdin)),ProbeResult(ProbeStatus.NO_RESPONSE),lambda:int(sys.argv[3]))
''')
    child=subprocess.run([sys.executable,str(script),str(db.path),str(after_commit),str(db.clock.now)],
        input=json.dumps(asdict(job)),text=True,capture_output=True,timeout=10)
    assert child.returncode==17
    if not after_commit:assert snapshot(db)==before
    db.repo.recover()
    db.clock.now+=1_000_001
    apply(db,'NO_RESPONSE')
    assert state(db)==('DOWN',2)
    with db.engine.connect() as c:assert c.scalar(select(func.count()).select_from(m.alerts))==1


def test_claim_limit_and_missed_ticks_do_not_create_backlog(db):
    with db.engine.begin() as c:
        for n in range(2,27):
            c.execute(m.devices.insert().values(id=n,name='lab',ipv4_address=2130706433+n))
            c.execute(m.configurations.insert().values(device_id=n,icmp_interval_seconds=1,snmp_interval_seconds=60))
    db.clock.now+=100_000_000_000
    jobs=db.repo.claim(OWNER,20,db.clock)
    assert len(jobs)==20
    for job in jobs:assert db.repo.complete(job,result('SUCCESS'),db.clock)
    assert len(db.repo.claim(OWNER,20,db.clock))==6


def test_existing_down_without_outage_fails_closed_without_synthetic_alert(db):
    with db.engine.begin() as c:c.execute(m.devices.update().values(availability_status='DOWN'))
    db.repo.recover();job=ticket(db);before=snapshot(db)
    with pytest.raises(MonitoringError,match='monitoring_state_alert_inconsistent'):
        db.repo.complete(job,result('NO_RESPONSE'),db.clock)
    assert snapshot(db)==before


def test_0003_upgrade_downgrade_preserves_existing_history(db):
    apply(db,'NO_RESPONSE');apply(db,'NO_RESPONSE');apply(db,'SUCCESS')
    historical=snapshot(db)
    command.downgrade(db.cfg,'0002')
    with db.engine.connect() as c:
        assert c.scalar(select(func.count()).select_from(m.icmp_checks))==3
        assert c.scalar(select(m.alerts.c.status))=='RESOLVED'
    command.upgrade(db.cfg,'head');command.upgrade(db.cfg,'head');command.check(db.cfg)
    with db.engine.connect() as c:
        assert c.scalar(select(m.icmp_monitoring_state.c.consecutive_failures))==0
        assert c.scalar(select(m.icmp_monitoring_state.c.last_checked_at))==historical[1][0][-2]
    assert [rows for i,rows in enumerate(snapshot(db)) if i!=1]==[rows for i,rows in enumerate(historical) if i!=1]
