"""PB-09 real DELETE/FULL transactions, native races and cancellation lifetime."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import sqlite3
import subprocess
import sys
from threading import Event

import pytest
from sqlalchemy import event, func, select

from network_monitoring.application.alerts import AlertManagement
from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.application.users import UserActor
from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.alerts import AlertRepository
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.monitoring import MonitoringRepository
from test_icmp_monitoring import db, apply, ticket, result
from test_user_management import observed_queue


@pytest.fixture
def alert_db(db):
    with db.engine.begin() as c:
        c.execute(m.roles.insert(),[dict(id=1,name='Administrator'),dict(id=2,name='Viewer')])
        c.execute(m.users.insert(),[dict(id=i,username='test-'+str(i),password_hash='test-only',role_id=role)
            for i,role in [(1,1),(2,2),(3,1)]])
        c.execute(m.auth_sessions.insert(),[dict(token_digest=letter*64,user_id=i,created_at_us=db.clock.now,
            last_seen_at_us=db.clock.now,absolute_expires_at_us=db.clock.now+43_200_000_000)
            for i,letter in [(1,'a'),(2,'b'),(3,'c')]])
    db.alerts=AlertRepository(db.engine)
    db.admin=UserActor(1,'a'*64);db.viewer=UserActor(2,'b'*64);db.second=UserActor(3,'c'*64)
    apply(db,'NO_RESPONSE');apply(db,'NO_RESPONSE')
    return db


def fingerprint(db):
    with db.engine.connect() as c:
        values=[list(map(tuple,c.execute(select(t).order_by(*t.primary_key.columns)).all()))
            for t in (m.devices,m.configurations,m.icmp_monitoring_state,m.icmp_checks,m.transitions,m.alerts)]
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def test_reads_do_not_change_business_history_or_sessions(alert_db):
    db=alert_db;before=fingerprint(db)
    with db.engine.connect() as c:sessions=c.execute(select(m.auth_sessions)).all()
    assert db.alerts.detail(db.viewer,db.clock,1).status=='OPEN'
    assert db.alerts.list_alerts(db.admin,db.clock,100,0,None)[1] is None
    assert fingerprint(db)==before
    with db.engine.connect() as c:assert c.execute(select(m.auth_sessions)).all()==sessions


@pytest.mark.parametrize('change',['demote','disable','revoke','idle-expiry','absolute-expiry','clock-rollback'])
def test_fresh_authority_after_writer_admission(alert_db,change):
    db=alert_db;gate=db.engine._writer_admission;held=gate.acquire();queued=observed_queue(gate)
    external=create_sqlite_engine(db.path,require_existing=True);before=fingerprint(db)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            pending=pool.submit(db.alerts.acknowledge,db.admin,db.clock,1)
            assert queued.wait(3)
            with external.connect().execution_options(sqlite_begin_immediate=True) as c:
                with c.begin():
                    if change=='demote':c.execute(m.users.update().where(m.users.c.id==1).values(role_id=2))
                    elif change=='disable':c.execute(m.users.update().where(m.users.c.id==1).values(enabled=False))
                    elif change=='revoke':c.execute(m.auth_sessions.update().where(m.auth_sessions.c.token_digest==db.admin.session_digest).values(revoked_at_us=db.clock.now))
            if change=='idle-expiry':db.clock.now+=1_800_000_000
            elif change=='absolute-expiry':db.clock.now+=43_200_000_000
            elif change=='clock-rollback':db.clock.now=999_999
        finally:gate.release(held);external.dispose()
        with pytest.raises(AuthFailure,match='^access_denied$'):pending.result(timeout=6)
    assert fingerprint(db)==before


def test_clock_is_sampled_once_after_wait_not_before(alert_db):
    db=alert_db;calls=[];gate=db.engine._writer_admission;held=gate.acquire();queued=observed_queue(gate)
    def sample():calls.append(db.clock.now);return db.clock.now
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            pending=pool.submit(db.alerts.acknowledge,db.admin,sample,1)
            assert queued.wait(3) and calls==[]
            db.clock.now+=123
        finally:gate.release(held)
        assert pending.result(timeout=6).acknowledged_at==db.clock.now
    assert calls==[db.clock.now]


@pytest.mark.parametrize('value',[True,-1,1.0,None,2**63,'before-creation'])
def test_invalid_ack_time_rolls_back(alert_db,value):
    db=alert_db
    if value=='before-creation':
        with db.engine.connect() as c:value=c.scalar(select(m.alerts.c.created_at))-1
    before=fingerprint(db)
    with pytest.raises(AuthFailure,match='^invalid_clock$'):
        db.alerts.acknowledge(db.admin,lambda:value,1)
    assert fingerprint(db)==before


@pytest.mark.parametrize('actor_kind',['viewer','wrong-user','wrong-digest','revoked'])
def test_bound_session_required_even_for_direct_repository_call(alert_db,actor_kind):
    db=alert_db
    actor={'viewer':db.viewer,'wrong-user':UserActor(3,db.admin.session_digest),
           'wrong-digest':UserActor(1,'f'*64),'revoked':db.admin}[actor_kind]
    if actor_kind=='revoked':
        with db.engine.begin() as c:c.execute(m.auth_sessions.update().values(revoked_at_us=db.clock.now))
    before=fingerprint(db)
    with pytest.raises(AuthFailure,match='^access_denied$'):db.alerts.acknowledge(actor,db.clock,1)
    assert fingerprint(db)==before


def test_two_independent_acknowledgers_have_one_winner(alert_db):
    db=alert_db;engines=[create_sqlite_engine(db.path,require_existing=True) for _ in range(3)]
    ready=[Event(),Event()]
    for index,engine in enumerate(engines[:2]):
        def entering(c,cursor,statement,parameters,context,many,signal=ready[index]):
            if statement=='BEGIN IMMEDIATE':signal.set()
        event.listen(engine,'before_cursor_execute',entering)
    def acknowledge(index):
        try:return AlertRepository(engines[index]).acknowledge([db.admin,db.second][index],db.clock,1)
        except AuthFailure as failure:return failure.code
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            with engines[2].connect().execution_options(sqlite_begin_immediate=True) as c:
                with c.begin():
                    jobs=[pool.submit(acknowledge,i) for i in range(2)]
                    assert all(signal.wait(3) for signal in ready)
            outcomes=[job.result(timeout=6) for job in jobs]
        winners=[outcome for outcome in outcomes if type(outcome) is not str]
        assert len(winners)==1 and 'alert_conflict' in outcomes
        current=db.alerts.detail(db.admin,db.clock,1)
        assert current==winners[0] and current.acknowledged_by_id in {1,3}
        assert current.acknowledged_at==db.clock.now
    finally:
        for engine in engines:engine.dispose()


@pytest.mark.parametrize('first',['acknowledge','recover'])
def test_recovery_racing_acknowledgement_in_both_serial_orders(alert_db,first):
    db=alert_db;job=ticket(db)
    engines={name:create_sqlite_engine(db.path,require_existing=True) for name in ('acknowledge','recover')}
    entered,waiting,release=Event(),Event(),Event()
    second='recover' if first=='acknowledge' else 'acknowledge'
    def hold_first(c,cursor,statement,parameters,context,many):
        if statement=='BEGIN IMMEDIATE':
            entered.set();assert release.wait(5)
    def observe_second(c,cursor,statement,parameters,context,many):
        if statement=='BEGIN IMMEDIATE':waiting.set()
    event.listen(engines[first],'after_cursor_execute',hold_first)
    event.listen(engines[second],'before_cursor_execute',observe_second)
    def run(name):
        try:
            if name=='acknowledge':return AlertRepository(engines[name]).acknowledge(db.admin,db.clock,1)
            return MonitoringRepository(engines[name]).complete(job,result('SUCCESS'),db.clock)
        except AuthFailure as failure:return failure.code
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            try:
                first_job=pool.submit(run,first);assert entered.wait(3)
                second_job=pool.submit(run,second);assert waiting.wait(3)
            finally:release.set()
            outcomes={first:first_job.result(timeout=6),second:second_job.result(timeout=6)}
        assert outcomes['recover'] is True
        current=db.alerts.detail(db.admin,db.clock,1)
        assert current.status=='RESOLVED' and current.resolved_at==db.clock.now
        if first=='acknowledge':
            assert outcomes['acknowledge'].status=='ACKNOWLEDGED'
            assert current.acknowledged_at==db.clock.now and current.acknowledged_by_id==1
        else:
            assert outcomes['acknowledge']=='alert_conflict'
            assert current.acknowledged_at is None and current.acknowledged_by_id is None
        before=fingerprint(db)
        assert not db.repo.complete(job,result('NO_RESPONSE'),db.clock)
        with pytest.raises(AuthFailure,match='^alert_conflict$'):db.alerts.acknowledge(db.second,db.clock,1)
        assert fingerprint(db)==before
        with db.engine.connect() as c:assert c.scalar(select(func.count()).select_from(m.alerts))==1
    finally:
        release.set()
        for engine in engines.values():engine.dispose()


def test_readback_failure_after_update_rolls_back(alert_db,monkeypatch):
    db=alert_db;before=fingerprint(db);dirty=[False];execute=db.engine.dialect.do_execute
    def fail(cursor,statement,parameters,context=None):
        if dirty[0] and statement.startswith('SELECT alerts.'):
            raise sqlite3.OperationalError('test-only readback failure')
        if statement.startswith('UPDATE alerts '):dirty[0]=True
        return execute(cursor,statement,parameters,context)
    with monkeypatch.context() as patch:
        patch.setattr(db.engine.dialect,'do_execute',fail)
        with pytest.raises(AuthFailure,match='^storage_unavailable$'):db.alerts.acknowledge(db.admin,db.clock,1)
    assert fingerprint(db)==before


@pytest.mark.parametrize('after_commit',[False,True])
def test_crash_around_ack_commit_cannot_split_or_overwrite_metadata(alert_db,tmp_path,after_commit):
    db=alert_db;before=fingerprint(db)
    script=tmp_path/'ack_crash.py'
    script.write_text('''import os,sys
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.alerts import AlertRepository
from network_monitoring.application.users import UserActor
engine=create_sqlite_engine(sys.argv[1]);original=engine.dialect.do_commit
def crash(connection):
    if sys.argv[2]=='True':original(connection)
    os._exit(17)
engine.dialect.do_commit=crash
AlertRepository(engine).acknowledge(UserActor(1,'a'*64),lambda:int(sys.argv[3]),1)
''')
    child=subprocess.run([sys.executable,str(script),str(db.path),str(after_commit),str(db.clock.now)],
        capture_output=True,timeout=10)
    assert child.returncode==17
    current=db.alerts.detail(db.admin,db.clock,1)
    if after_commit:
        assert current.status=='ACKNOWLEDGED' and current.acknowledged_at==db.clock.now and current.acknowledged_by_id==1
        with pytest.raises(AuthFailure,match='^alert_conflict$'):db.alerts.acknowledge(db.second,db.clock,1)
        assert db.alerts.detail(db.admin,db.clock,1)==current
    else:
        assert fingerprint(db)==before and current.status=='OPEN'
        assert db.alerts.acknowledge(db.second,db.clock,1).acknowledged_by_id==3


def test_cancelled_ack_drains_native_work_before_shutdown(alert_db,monkeypatch):
    db=alert_db;gate=db.engine._writer_admission;held=gate.acquire();queued=observed_queue(gate)
    async def scenario():
        executor=DatabaseExecutor();joining=Event();shutdown=executor._executor.shutdown
        def observed_shutdown(*args,**kwargs):joining.set();return shutdown(*args,**kwargs)
        monkeypatch.setattr(executor._executor,'shutdown',observed_shutdown)
        try:
            pending=asyncio.create_task(executor.run(db.alerts.acknowledge,db.admin,db.clock,1))
            assert await asyncio.to_thread(queued.wait,3)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):await pending
            assert executor._active==1
            closing=asyncio.create_task(executor.aclose())
            assert await asyncio.to_thread(joining.wait,3)
            assert not closing.done() and gate.snapshot()['owner']==1
        finally:gate.release(held)
        await asyncio.wait_for(closing,6)
        assert executor._active==0 and executor._closed
    asyncio.run(scenario())
    assert db.alerts.detail(db.admin,db.clock,1).status=='ACKNOWLEDGED'
    with pytest.raises(AuthFailure,match='^alert_conflict$'):db.alerts.acknowledge(db.admin,db.clock,1)
    assert db.engine._writer_admission.snapshot()['owner']==0


def test_executor_capacity_rejects_ack_without_business_write(alert_db):
    db=alert_db;before=fingerprint(db)
    async def scenario():
        executor=DatabaseExecutor();release=Event();started=[Event() for _ in range(executor.CAPACITY)]
        def occupy(index):started[index].set();assert release.wait(8)
        jobs=[asyncio.create_task(executor.run(occupy,i)) for i in range(executor.CAPACITY)]
        try:
            assert await asyncio.to_thread(lambda:all(signal.wait(3) for signal in started))
            with pytest.raises(AuthFailure,match='^storage_unavailable$'):
                await executor.run(db.alerts.acknowledge,db.admin,db.clock,1)
        finally:
            release.set();await asyncio.gather(*jobs);await executor.aclose()
        assert executor._active==0
    asyncio.run(scenario());assert fingerprint(db)==before


def test_100_simulated_outage_cycles_preserve_unique_alerts_and_acknowledgements(alert_db):
    db=alert_db
    for episode in range(100):
        if episode:
            apply(db,'NO_RESPONSE');apply(db,'NO_RESPONSE')
        apply(db,'NO_RESPONSE')  # Remaining DOWN must not create another alert.
        if episode%2==0:db.alerts.acknowledge(db.admin,db.clock,episode+1)
        apply(db,'SUCCESS')
    with db.engine.connect() as c:
        rows=c.execute(select(m.alerts.c.status,m.alerts.c.acknowledged_at,m.alerts.c.acknowledged_by_id)).all()
        assert len(rows)==100 and all(row.status=='RESOLVED' for row in rows)
        assert sum(row.acknowledged_at is not None and row.acknowledged_by_id==1 for row in rows)==50


def test_application_rejects_unbounded_or_noncanonical_arguments_before_io():
    class NoIO:
        async def _db_work(self,*args):raise AssertionError('invalid input reached storage')
    service=AlertManagement(NoIO(),object())
    async def scenario():
        for kwargs in [dict(limit=0),dict(limit=101),dict(limit=True),dict(after_id=-1),
                       dict(after_id=True),dict(status='open'),dict(status=[]),dict(status=True)]:
            with pytest.raises(AuthFailure):await service.list_alerts(None,**kwargs)
        for value in [0,-1,True,1.0,2**63]:
            with pytest.raises(AuthFailure):await service.detail(None,value)
            with pytest.raises(AuthFailure):await service.acknowledge(None,value)
    asyncio.run(scenario())
