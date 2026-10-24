"""PB-10 read snapshots, typed query bounds and native cancellation lifetime."""
import asyncio
import hashlib
import json
from threading import Event
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import event,select

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.application.icmp_history import HistoryQuery,IcmpHistory
from network_monitoring.application.users import UserActor
from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.icmp_history import IcmpHistoryRepository
from network_monitoring.infrastructure.persistence.monitoring import MonitoringRepository
from test_icmp_monitoring import db,ticket,result
from test_alert_transactions import alert_db


def fingerprint(db):
    with db.engine.connect() as c:
        rows=[list(map(tuple,c.execute(select(t).order_by(*t.primary_key.columns)).all()))
            for t in m.metadata.sorted_tables]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


@pytest.mark.parametrize('role',['admin','viewer'])
def test_native_retrieval_only_reads_and_samples_authorization_in_transaction(alert_db,role):
    db=alert_db;before=fingerprint(db);statements=[];samples=[]
    def observe(c,cursor,statement,parameters,context,many):
        statements.append(statement)
        assert not statement.startswith(('INSERT ','UPDATE ','DELETE ','BEGIN IMMEDIATE','CREATE ','DROP '))
    def clock():
        assert 'BEGIN' in statements
        samples.append(db.clock.now);return db.clock.now
    event.listen(db.engine,'before_cursor_execute',observe)
    try:
        page=IcmpHistoryRepository(db.engine).retrieve(getattr(db,role),clock,1,HistoryQuery(0,2**63-1))
    finally:event.remove(db.engine,'before_cursor_execute',observe)
    assert samples==[db.clock.now] and len(page.checks)==2
    assert all(check.outcome=='NO_RESPONSE' and check.rtt_ms is None for check in page.checks)
    assert fingerprint(db)==before


@pytest.mark.parametrize('actor',['wrong-user','wrong-digest','malformed','missing'])
def test_read_requires_a_live_bound_actor(alert_db,actor):
    db=alert_db;before=fingerprint(db)
    chosen={'wrong-user':UserActor(3,db.admin.session_digest),'wrong-digest':UserActor(1,'f'*64),
        'malformed':UserActor(1,'bad'),'missing':None}[actor]
    with pytest.raises(AuthFailure,match='^access_denied$'):
        IcmpHistoryRepository(db.engine).retrieve(chosen,db.clock,1,HistoryQuery(0,2**63-1))
    assert fingerprint(db)==before


@pytest.mark.parametrize('value',[True,-1,1.0,None,2**63])
def test_bad_server_clock_cannot_grant_history_access(alert_db,value):
    db=alert_db;before=fingerprint(db)
    with pytest.raises(AuthFailure,match='^invalid_clock$'):
        IcmpHistoryRepository(db.engine).retrieve(db.admin,lambda:value,1,HistoryQuery(0,2**63-1))
    assert fingerprint(db)==before


def test_read_snapshot_remains_consistent_during_atomic_t11_recovery(alert_db):
    db=alert_db;job=ticket(db)
    reader_engine=create_sqlite_engine(db.path,require_existing=True)
    writer_engine=create_sqlite_engine(db.path,require_existing=True)
    entered,release,committing=Event(),Event(),Event()
    def hold_reader(c,cursor,statement,parameters,context,many):
        if statement.startswith('SELECT devices.id,'):
            entered.set();assert release.wait(5)
    event.listen(reader_engine,'after_cursor_execute',hold_reader)
    event.listen(writer_engine,'commit',lambda c:committing.set())
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            try:
                reading=pool.submit(IcmpHistoryRepository(reader_engine).retrieve,db.admin,db.clock,1,HistoryQuery(0,2**63-1))
                assert entered.wait(3)
                recovering=pool.submit(MonitoringRepository(writer_engine).complete,job,result('SUCCESS'),db.clock)
                assert committing.wait(3)
            finally:release.set()
            previous=reading.result(timeout=6);assert recovering.result(timeout=6)
        assert [check.outcome for check in previous.checks]==['NO_RESPONSE','NO_RESPONSE']
        current=IcmpHistoryRepository(db.engine).retrieve(db.admin,db.clock,1,HistoryQuery(0,2**63-1))
        assert [check.outcome for check in current.checks]==['NO_RESPONSE','NO_RESPONSE','SUCCESS']
        with db.engine.connect() as c:
            assert c.scalar(select(m.devices.c.availability_status))=='UP'
            assert c.scalar(select(m.icmp_monitoring_state.c.consecutive_failures))==0
            assert c.scalar(select(m.alerts.c.status))=='RESOLVED'
    finally:
        release.set();reader_engine.dispose();writer_engine.dispose()


def test_continuation_after_removed_anchor_keeps_equal_timestamp_records(alert_db):
    db=alert_db;repo=IcmpHistoryRepository(db.engine)
    with db.engine.begin() as c:
        stamp=c.scalar(select(m.icmp_checks.c.checked_at).where(m.icmp_checks.c.id==1))
        c.execute(m.icmp_checks.insert().values(id=3,device_id=1,checked_at=stamp,outcome='EXECUTION_ERROR'))
    first=repo.retrieve(db.admin,db.clock,1,HistoryQuery(0,2**63-1,1))
    assert first.checks[0].id==1
    cursor=first.next_cursor
    # Simulate a future retention operation in a disposable fixture; the API
    # adds no delete/retention behavior and never requires the anchor to exist.
    with db.engine.begin() as c:c.execute(m.icmp_checks.delete().where(m.icmp_checks.c.id==1))
    before=fingerprint(db)
    next_page=repo.retrieve(db.admin,db.clock,1,HistoryQuery(0,2**63-1,100,cursor.after_checked_at,cursor.after_id))
    assert [check.id for check in next_page.checks]==[3,2]
    assert fingerprint(db)==before


def test_one_page_fetch_is_limited_even_when_history_is_large(alert_db):
    db=alert_db;repo=IcmpHistoryRepository(db.engine);queries=[]
    with db.engine.begin() as c:
        c.execute(m.icmp_checks.insert(),[dict(device_id=1,checked_at=5_000_000+i,outcome='NO_RESPONSE') for i in range(150)])
    def bounded(c,cursor,statement,parameters,context,many):
        if statement.startswith('SELECT icmp_checks.'):
            queries.append(statement)
            assert 'LIMIT' in statement and 'OFFSET' in statement
            # SQLAlchemy renders a constant zero OFFSET for SQLite LIMIT; no
            # client offset, COUNT or unbounded materialization is requested.
            assert parameters[-2:]==(101,0)
    event.listen(db.engine,'before_cursor_execute',bounded)
    try:page=repo.retrieve(db.admin,db.clock,1,HistoryQuery(0,2**63-1))
    finally:event.remove(db.engine,'before_cursor_execute',bounded)
    assert len(page.checks)==100 and page.next_cursor is not None and len(queries)==1


def test_cancelled_read_retains_native_slot_until_shutdown_drain(alert_db,monkeypatch):
    db=alert_db;before=fingerprint(db);entered,release=Event(),Event();execute=db.engine.dialect.do_execute
    def paused(cursor,statement,parameters,context=None):
        if statement.startswith('SELECT icmp_checks.'):
            entered.set();assert release.wait(6)
        return execute(cursor,statement,parameters,context)
    async def scenario():
        executor=DatabaseExecutor();joining=Event();shutdown=executor._executor.shutdown
        def observed_shutdown(*args,**kwargs):joining.set();return shutdown(*args,**kwargs)
        monkeypatch.setattr(executor._executor,'shutdown',observed_shutdown)
        service=IcmpHistory(SimpleNamespace(_db_work=executor.run,_now=db.clock),IcmpHistoryRepository(db.engine))
        with monkeypatch.context() as patch:
            patch.setattr(db.engine.dialect,'do_execute',paused)
            try:
                pending=asyncio.create_task(service.retrieve(db.admin,1,from_us=0,to_us=2**63-1))
                assert await asyncio.to_thread(entered.wait,3)
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):await pending
                assert executor._active==1
                closing=asyncio.create_task(executor.aclose())
                assert await asyncio.to_thread(joining.wait,3)
                assert not closing.done()
            finally:
                release.set();await executor.aclose()
            await closing
        assert executor._closed and executor._active==0
    asyncio.run(scenario());assert fingerprint(db)==before


def test_typed_query_rejects_bad_inputs_before_native_dispatch():
    class NoIO:
        async def _db_work(self,*args):raise AssertionError('invalid history query reached storage')
    service=IcmpHistory(NoIO(),object())
    invalid=[dict(from_us=True),dict(from_us=-1),dict(from_us=1.0),dict(from_us=None),
        dict(to_us=2**63),dict(from_us=301),dict(limit=0),dict(limit=101),dict(limit=True),
        dict(after_id=1),dict(after_checked_at=1),dict(after_checked_at=True,after_id=1),
        dict(after_checked_at=100,after_id=0),dict(after_checked_at=301,after_id=1)]
    async def scenario():
        for change in invalid:
            with pytest.raises(AuthFailure):
                await service.retrieve(None,1,**(dict(from_us=0,to_us=300)|change))
        for identifier in [0,-1,True,1.0,2**63]:
            with pytest.raises(AuthFailure):await service.retrieve(None,identifier,from_us=0,to_us=300)
    asyncio.run(scenario())
